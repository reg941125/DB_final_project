"""Business logic: H3 matching, dispatch, trip lifecycle, payment, rating."""
import math
import h3

from . import analytics

H3_RES = 8            # ~0.7 km^2 hexagons
MAX_RINGS = 3         # search up to ring 3 (37 cells)
DISPATCH_TIMEOUT = 30  # seconds a notified driver has to respond before the search moves on
BASE_FARE = 70
PER_KM = 15

NEXT_TRIP_STATUS = {"assigned": "arrived", "arrived": "ongoing", "ongoing": "completed"}


class ServiceError(Exception):
    pass


def cell(lat, lng):
    return h3.latlng_to_cell(float(lat), float(lng), H3_RES)


def haversine_km(lat1, lng1, lat2, lng2):
    lat1, lng1, lat2, lng2 = map(float, (lat1, lng1, lat2, lng2))
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def estimate_fare(plat, plng, dlat, dlng):
    return round(BASE_FARE + PER_KM * haversine_km(plat, plng, dlat, dlng), 2)


def check_coord(lat, lng):
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ServiceError("經緯度超出範圍")


# ---------- drivers ----------
def available_drivers_in_disk(db, lat, lng, radius):
    """Available drivers whose current H3 cell lies within `radius` rings of (lat,lng)."""
    disk = set(h3.grid_disk(cell(lat, lng), radius))
    rows = db.execute(
        """SELECT d.user_id, dl.latitude, dl.longitude
           FROM driver d JOIN driver_location dl ON dl.driver_id = d.user_id
           WHERE d.status = 'available'
             AND EXISTS (SELECT 1 FROM vehicle v WHERE v.driver_id = d.user_id AND v.deleted_at IS NULL)"""
    ).fetchall()
    return [r for r in rows if cell(r["latitude"], r["longitude"]) in disk]


def set_driver_status(db, driver_id, status):
    if status not in ("online", "offline"):
        raise ServiceError("無效狀態")
    cur = db.execute("SELECT status FROM driver WHERE user_id=%s", (driver_id,)).fetchone()
    if cur["status"] == "busy":
        raise ServiceError("執行行程中,無法切換上下線")
    new = "available" if status == "online" else "offline"
    if new == "available":
        has_loc = db.execute("SELECT 1 FROM driver_location WHERE driver_id=%s", (driver_id,)).fetchone()
        has_car = db.execute("SELECT 1 FROM vehicle WHERE driver_id=%s AND deleted_at IS NULL", (driver_id,)).fetchone()
        if not has_loc:
            raise ServiceError("請先更新目前位置")
        if not has_car:
            raise ServiceError("請先登記至少一輛車輛")
    db.execute("UPDATE driver SET status=%s WHERE user_id=%s", (new, driver_id))


def update_location(db, driver_id, lat, lng):
    check_coord(lat, lng)
    with db.transaction():
        db.execute(
            """INSERT INTO driver_location(driver_id, latitude, longitude, updated_at)
               VALUES (%s,%s,%s,LOCALTIMESTAMP(0))
               ON CONFLICT(driver_id) DO UPDATE SET latitude=excluded.latitude,
                 longitude=excluded.longitude, updated_at=excluded.updated_at""",
            (driver_id, lat, lng),
        )
        analytics.record(db, "driver_location_reported", driver_id=driver_id, driver_h3=cell(lat, lng))


def add_vehicle(db, driver_id, plate, brand, model, color):
    with db.transaction():
        db.execute("SELECT 1 FROM driver WHERE user_id=%s FOR UPDATE", (driver_id,))
        db.execute(
            """INSERT INTO vehicle(license_plate,driver_id,brand,model,color,is_in_use)
               VALUES (%s,%s,%s,%s,%s, NOT EXISTS (
                   SELECT 1 FROM vehicle WHERE driver_id=%s AND is_in_use
               ))""",
            (plate, driver_id, brand, model, color, driver_id),
        )


def use_vehicle(db, driver_id, plate):
    with db.transaction():
        driver = db.execute("SELECT status FROM driver WHERE user_id=%s FOR UPDATE", (driver_id,)).fetchone()
        if driver["status"] == "busy":
            raise ServiceError("行程進行中，完成後才能切換車輛。")
        vehicle = db.execute(
            "SELECT is_in_use FROM vehicle WHERE driver_id=%s AND license_plate=%s AND deleted_at IS NULL",
            (driver_id, plate)).fetchone()
        if vehicle is None:
            raise ServiceError("請選擇您自己的車輛。")
        if vehicle["is_in_use"]:
            return
        db.execute("UPDATE vehicle SET is_in_use=FALSE WHERE driver_id=%s AND is_in_use", (driver_id,))
        db.execute("UPDATE vehicle SET is_in_use=TRUE WHERE driver_id=%s AND license_plate=%s", (driver_id, plate))


def delete_vehicle(db, driver_id, plate):
    with db.transaction():
        db.execute("SELECT 1 FROM driver WHERE user_id=%s FOR UPDATE", (driver_id,))
        vehicle = db.execute(
            "SELECT is_in_use, deleted_at FROM vehicle WHERE driver_id=%s AND license_plate=%s",
            (driver_id, plate)).fetchone()
        if vehicle is None:
            raise ServiceError("請選擇您自己的車輛。")
        if vehicle["is_in_use"]:
            raise ServiceError("請先切換車輛，再刪除這輛車。")
        if vehicle["deleted_at"] is None:
            db.execute("UPDATE vehicle SET deleted_at=LOCALTIMESTAMP(0) WHERE driver_id=%s AND license_plate=%s",
                       (driver_id, plate))


# ---------- ride requests / dispatch ----------
def active_request(db, passenger_id):
    return db.execute(
        """SELECT r.* FROM ride_request r LEFT JOIN trip t ON t.request_id = r.request_id
           WHERE r.passenger_id=%s AND (r.status='pending'
              OR (r.status='matched' AND t.status IN ('assigned','arrived','ongoing')))
           ORDER BY r.request_id DESC LIMIT 1""",
        (passenger_id,),
    ).fetchone()


PAYMENT_METHODS = ("card", "cash")


def record_payment(db, trip_id, amount, status, ptype):
    db.execute("""INSERT INTO payment(trip_id, payment_time, amount, payment_status, payment_type)
                  VALUES (%s, LOCALTIMESTAMP(0), %s, %s, %s)""", (trip_id, amount, status, ptype))


def create_request(db, passenger_id, plat, plng, dlat, dlng, payment_type, search_id=None):
    if payment_type not in PAYMENT_METHODS:
        raise ServiceError("請選擇付款方式")
    check_coord(plat, plng)
    check_coord(dlat, dlng)
    db.execute("BEGIN")
    try:
        # lock the passenger row so two concurrent requests cannot both pass the check
        db.execute("SELECT 1 FROM passenger WHERE user_id=%s FOR UPDATE", (passenger_id,))
        if active_request(db, passenger_id):
            raise ServiceError("您已有一筆尚未完成的叫車請求")
        fare = estimate_fare(plat, plng, dlat, dlng)
        rid = db.execute(
            """INSERT INTO ride_request(passenger_id, pickup_latitude, pickup_longitude,
               destination_latitude, destination_longitude, estimated_fare, payment_type)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING request_id""",
            (passenger_id, plat, plng, dlat, dlng, fare, payment_type),
        ).fetchone()["request_id"]
        pickup_h3 = cell(plat, plng)
        analytics.record(
            db, "request_created", request_id=rid, pickup_h3=pickup_h3,
            **analytics.attribute_search(db, search_id, passenger_id, pickup_h3),
        )
        expand_search(db, rid)
        db.execute("COMMIT")
        return rid
    except Exception:
        db.execute("ROLLBACK")
        raise


def expand_search(db, request_id):
    """Notify not-yet-notified available drivers, ring by ring (1..MAX_RINGS).
    Drivers that already received (and rejected) this request are never re-notified.
    If nobody is left within the max range, the request becomes 'unavailable'."""
    req = db.execute("SELECT * FROM ride_request WHERE request_id=%s", (request_id,)).fetchone()
    notified = {r["driver_id"] for r in db.execute(
        "SELECT driver_id FROM dispatch_notification WHERE request_id=%s", (request_id,))}
    pickup_h3 = cell(req["pickup_latitude"], req["pickup_longitude"])
    for radius in range(1, MAX_RINGS + 1):
        cands = [d for d in available_drivers_in_disk(
            db, req["pickup_latitude"], req["pickup_longitude"], radius)
            if d["user_id"] not in notified]
        analytics.record(db, "search_checked", request_id=request_id, pickup_h3=pickup_h3,
                         search_radius=radius, candidate_count=len(cands))
        if cands:
            for d in cands:
                db.execute("INSERT INTO dispatch_notification(request_id, driver_id) VALUES (%s,%s)",
                           (request_id, d["user_id"]))
            return True
    db.execute("UPDATE ride_request SET status='unavailable' WHERE request_id=%s", (request_id,))
    analytics.record(db, "request_unavailable", request_id=request_id, pickup_h3=pickup_h3)
    return False


def expire_stale_dispatch(db, request_id):
    """Time out notifications nobody answered within DISPATCH_TIMEOUT and, once no driver is
    left to answer, widen the search. There is no background job: this runs whenever the
    passenger or a notified driver polls, so the request keeps moving while anyone is watching.
    The request row is locked so a timeout can never race a driver accepting the same request."""
    db.execute("BEGIN")
    try:
        req = db.execute("SELECT status FROM ride_request WHERE request_id=%s FOR UPDATE",
                         (request_id,)).fetchone()
        if req and req["status"] == "pending":
            timed_out = db.execute(
                """UPDATE dispatch_notification SET response_status='expired', responded_at=LOCALTIMESTAMP(0)
                   WHERE request_id=%s AND response_status='pending'
                     AND notified_at <= LOCALTIMESTAMP(0) - make_interval(secs => %s::float8)""",
                (request_id, DISPATCH_TIMEOUT)).rowcount
            still = db.execute("""SELECT 1 FROM dispatch_notification
                                  WHERE request_id=%s AND response_status='pending'""",
                               (request_id,)).fetchone()
            if timed_out and not still:
                expand_search(db, request_id)
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


def expire_driver_offers(db, driver_id):
    """Run the timeout check for every request this driver currently has an open offer for."""
    for row in db.execute("""SELECT request_id FROM dispatch_notification
                             WHERE driver_id=%s AND response_status='pending'""", (driver_id,)).fetchall():
        expire_stale_dispatch(db, row["request_id"])


def respond(db, driver_id, request_id, accept, license_plate=None):
    db.execute("BEGIN")
    try:
        # row lock: only one driver can win the request, others see it as already taken
        req = db.execute("SELECT * FROM ride_request WHERE request_id=%s FOR UPDATE",
                         (request_id,)).fetchone()
        n = db.execute(
            "SELECT * FROM dispatch_notification WHERE request_id=%s AND driver_id=%s",
            (request_id, driver_id)).fetchone()
        if not n or n["response_status"] != "pending" or req["status"] != "pending":
            raise ServiceError("此請求已無法回應(已被承接、取消或失敗)")
        if not accept:
            db.execute("""UPDATE dispatch_notification SET response_status='rejected',
                          responded_at=LOCALTIMESTAMP(0)
                          WHERE request_id=%s AND driver_id=%s""", (request_id, driver_id))
            still = db.execute("""SELECT 1 FROM dispatch_notification
                                  WHERE request_id=%s AND response_status='pending'""",
                               (request_id,)).fetchone()
            if not still:
                expand_search(db, request_id)
            db.execute("COMMIT")
            return None
        drv = db.execute("SELECT status FROM driver WHERE user_id=%s FOR UPDATE",
                         (driver_id,)).fetchone()
        if drv["status"] != "available":
            raise ServiceError("您目前不具接單資格")
        car = db.execute(
            "SELECT license_plate FROM vehicle WHERE driver_id=%s AND is_in_use AND deleted_at IS NULL",
            (driver_id,)).fetchone()
        if not car:
            raise ServiceError("請先在車輛管理選擇使用中的車輛。")
        if license_plate and license_plate != car["license_plate"]:
            raise ServiceError("使用中的車輛已變更，請確認後再接單。")
        db.execute("""UPDATE dispatch_notification SET response_status='accepted',
                      responded_at=LOCALTIMESTAMP(0)
                      WHERE request_id=%s AND driver_id=%s""", (request_id, driver_id))
        db.execute("""UPDATE dispatch_notification SET response_status='expired',
                      responded_at=LOCALTIMESTAMP(0)
                      WHERE request_id=%s AND response_status='pending'""", (request_id,))
        db.execute("UPDATE ride_request SET status='matched' WHERE request_id=%s", (request_id,))
        db.execute("UPDATE driver SET status='busy' WHERE user_id=%s", (driver_id,))
        tid = db.execute(
            """INSERT INTO trip(request_id, driver_id, license_plate, fare)
               VALUES (%s,%s,%s,%s) RETURNING trip_id""",
            (request_id, driver_id, car["license_plate"], req["estimated_fare"])).fetchone()["trip_id"]
        if req["payment_type"] != "cash":
            # card: charge the confirmed fare as soon as a driver is matched
            record_payment(db, tid, req["estimated_fare"], "succeeded", req["payment_type"])
        analytics.record(db, "matched", request_id=request_id, driver_id=driver_id, trip_id=tid,
                         pickup_h3=cell(req["pickup_latitude"], req["pickup_longitude"]))
        db.execute("COMMIT")
        return tid
    except Exception:
        db.execute("ROLLBACK")
        raise


def cancel_request(db, passenger_id, request_id):
    db.execute("BEGIN")
    try:
        req = db.execute("""SELECT * FROM ride_request WHERE request_id=%s AND passenger_id=%s
                            FOR UPDATE""", (request_id, passenger_id)).fetchone()
        if not req:
            raise ServiceError("找不到請求")
        # Serialize cancellation with the driver's trip transitions.
        trip = db.execute("SELECT * FROM trip WHERE request_id=%s FOR UPDATE",
                          (request_id,)).fetchone()
        if req["status"] == "pending":
            db.execute("""UPDATE dispatch_notification SET response_status='expired',
                          responded_at=LOCALTIMESTAMP(0)
                          WHERE request_id=%s AND response_status='pending'""", (request_id,))
        elif req["status"] == "matched" and trip and trip["status"] in ("assigned", "arrived"):
            db.execute("UPDATE trip SET status='cancelled' WHERE trip_id=%s", (trip["trip_id"],))
            db.execute("UPDATE driver SET status='available' WHERE user_id=%s", (trip["driver_id"],))
            refund_payment(db, trip["trip_id"])
        else:
            raise ServiceError("行程已開始或請求已結束,無法取消")
        db.execute("""UPDATE ride_request SET status='cancelled',
                      cancelled_at=LOCALTIMESTAMP(0) WHERE request_id=%s""", (request_id,))
        analytics.record(db, "request_cancelled", request_id=request_id,
                         pickup_h3=cell(req["pickup_latitude"], req["pickup_longitude"]))
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


def refund_payment(db, trip_id):
    """Refund a charge taken at match time; the original charge row is kept for the record."""
    charged = db.execute("""SELECT amount, payment_type FROM payment
                            WHERE trip_id=%s AND payment_status='succeeded'""", (trip_id,)).fetchone()
    refunded = db.execute("SELECT 1 FROM payment WHERE trip_id=%s AND payment_status='refunded'",
                          (trip_id,)).fetchone()
    if charged and not refunded:
        record_payment(db, trip_id, charged["amount"], "refunded", charged["payment_type"])


# ---------- trip lifecycle ----------
def advance_trip(db, driver_id, trip_id):
    db.execute("BEGIN")
    try:
        t = db.execute("SELECT * FROM trip WHERE trip_id=%s AND driver_id=%s FOR UPDATE",
                       (trip_id, driver_id)).fetchone()
        if not t or t["status"] not in NEXT_TRIP_STATUS:
            raise ServiceError("行程無法更新")
        new = NEXT_TRIP_STATUS[t["status"]]
        if new == "arrived":
            db.execute("UPDATE trip SET status=%s, arrived_at=LOCALTIMESTAMP(0) WHERE trip_id=%s",
                       (new, trip_id))
        elif new == "ongoing":
            db.execute("UPDATE trip SET status=%s, start_time=LOCALTIMESTAMP(0) WHERE trip_id=%s",
                       (new, trip_id))
        elif new == "completed":
            db.execute("UPDATE trip SET status=%s, end_time=LOCALTIMESTAMP(0) WHERE trip_id=%s",
                       (new, trip_id))
            db.execute("UPDATE driver SET status='available' WHERE user_id=%s", (driver_id,))
            method = db.execute("SELECT payment_type FROM ride_request WHERE request_id=%s",
                                (t["request_id"],)).fetchone()["payment_type"]
            paid = db.execute("SELECT 1 FROM payment WHERE trip_id=%s AND payment_status='succeeded'",
                              (trip_id,)).fetchone()
            if method == "cash" and not paid:
                # demo: cash is handed over before getting out, so the trip completes as paid
                record_payment(db, trip_id, t["fare"], "succeeded", "cash")
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


# ---------- payment / rating ----------
def rate(db, user_id, role, trip_id, score, comment):
    if score not in range(1, 6):
        raise ServiceError("評分需為 1~5")
    t = db.execute("""SELECT t.driver_id, r.passenger_id, t.status FROM trip t
                      JOIN ride_request r USING(request_id) WHERE t.trip_id=%s""", (trip_id,)).fetchone()
    owner = t and (t["passenger_id"] if role == "passenger" else t["driver_id"])
    if not t or owner != user_id or t["status"] != "completed":
        raise ServiceError("僅能評價自己已完成的行程")
    try:
        db.execute("INSERT INTO rating(trip_id,type,score,comment) VALUES (%s,%s,%s,%s)",
                   (trip_id, role, score, comment[:500]))
    except Exception:
        raise ServiceError("此行程您已評價過")
