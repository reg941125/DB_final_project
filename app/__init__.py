import functools
import re
from datetime import date
from dotenv import load_dotenv
import psycopg
from redis.exceptions import RedisError
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import db as dbm
from . import services as svc
from . import analytics
from .locations import DriverLocations

# Demo places (lat, lng) so users don't have to type coordinates.
PLACES = {
    "台大正門": (25.0173, 121.5398),
    "公館捷運站": (25.0147, 121.5340),
    "台北 101": (25.0340, 121.5645),
    "台北車站": (25.0478, 121.5170),
    "松山機場": (25.0697, 121.5522),
    "南港展覽館": (25.0553, 121.6176),
}

WEEKDAYS = "一二三四五六日"


def day_heading(day):
    text = f"{day.month} 月 {day.day} 日 星期{WEEKDAYS[day.weekday()]}"
    return text if day.year == date.today().year else f"{day.year} 年 {text}"


def group_by_day(records, time_key):
    """Split records (already sorted newest first) into [{"title", "records"}] by calendar day."""
    groups = []
    for record in records:
        day = record[time_key].date()
        if not groups or groups[-1]["day"] != day:
            groups.append({"day": day, "title": day_heading(day), "records": []})
        groups[-1]["records"].append(record)
    return groups


def record_category(status):
    """Bucket a request/trip status into the history page's filter categories."""
    if status in ("completed", "cancelled"):
        return status
    if status in ("unavailable", "expired"):
        return "failed"
    return "active"


def minutes_between(start, end):
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() // 60))


def create_app(database_url=None):
    load_dotenv()
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "dev-change-me"
    app.config["DATABASE_URL"] = database_url or dbm.default_url()
    locations = DriverLocations.from_environment(app.config["DATABASE_URL"])
    app.extensions["driver_locations"] = locations
    app.teardown_appcontext(dbm.close_db)
    app.jinja_env.globals.update(PLACES=PLACES)
    ZH = {"pending": "媒合中", "matched": "已媒合", "unavailable": "附近無司機", "cancelled": "已取消",
          "expired": "已逾時", "assigned": "司機前往中", "arrived": "司機已抵達", "ongoing": "行程中",
          "completed": "已完成", "offline": "離線", "available": "上線可接單", "busy": "任務中",
          "cash": "現金", "card": "信用卡", "mobile": "行動支付", "succeeded": "已付款",
          "failed": "失敗", "refunded": "已退款"}
    app.jinja_env.filters["zh"] = lambda v: ZH.get(v, v)

    dbm.ensure_database(app.config["DATABASE_URL"])
    if not dbm.table_exists(app.config["DATABASE_URL"]):
        dbm.init_db(app.config["DATABASE_URL"])
    else:
        dbm.ensure_vehicle_selection(app.config["DATABASE_URL"])
        dbm.remove_request_payment_type(app.config["DATABASE_URL"])
        dbm.ensure_trip_timeline(app.config["DATABASE_URL"])
        with dbm.connect(app.config["DATABASE_URL"]) as conn:
            conn.execute(analytics.OUTBOX_DDL)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_trip ON payment(trip_id, payment_id)")

    # ---------- helpers ----------
    def login_required(role):
        def deco(f):
            @functools.wraps(f)
            def wrapper(*a, **kw):
                if session.get("role") != role or "user_id" not in session:
                    return redirect(url_for("login"))
                return f(*a, **kw)
            return wrapper
        return deco

    def place(prefix):
        """Read (lat,lng) from a preset select or custom fields."""
        name = request.form.get(prefix + "_place")
        if name in PLACES:
            return PLACES[name]
        try:
            return float(request.form[prefix + "_lat"]), float(request.form[prefix + "_lng"])
        except (KeyError, ValueError):
            raise svc.ServiceError("請選擇地點或輸入正確的經緯度")

    def guarded(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except svc.ServiceError as e:
            flash(str(e), "error")
        except psycopg.IntegrityError as e:
            flash(f"資料不符合限制:{e}", "error")

    @app.errorhandler(RedisError)
    def redis_unavailable(error):
        app.logger.error("Redis location store unavailable (%s)", type(error).__name__)
        message = "定位服務暫時無法使用，請稍後再試。"
        if request.path.startswith("/api/"):
            return {"ok": False, "error": message}, 503
        return message, 503

    @app.route("/favicon.ico")
    def favicon():
        return "", 204

    @app.route("/")
    def index():
        role = session.get("role")
        if "user_id" in session and role in ("passenger", "driver"):
            return redirect(url_for(role))
        return redirect(url_for("login"))

    # ---------- auth ----------
    @app.before_request
    def reset_identity_on_auth_pages():
        if request.endpoint in ("login", "register"):
            for key in ("user_id", "role", "name"):
                session.pop(key, None)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            f = request.form
            roles = f.getlist("roles")
            if not roles:
                flash("請至少選擇一種身分", "error")
                return render_template("register.html")
            if "driver" in roles and not f.get("license_no", "").strip():
                flash("司機需填寫駕照號碼", "error")
                return render_template("register.html")
            db = dbm.get_db()
            try:
                db.execute("BEGIN")
                uid = db.execute(
                    """INSERT INTO app_user(phone_number,email,name,password)
                       VALUES (%s,%s,%s,%s) RETURNING user_id""",
                    (f["phone"], f.get("email") or None, f["name"],
                     generate_password_hash(f["password"]))).fetchone()["user_id"]
                if "passenger" in roles:
                    db.execute("INSERT INTO passenger(user_id) VALUES (%s)", (uid,))
                if "driver" in roles:
                    db.execute("INSERT INTO driver(user_id, license_no) VALUES (%s,%s)",
                               (uid, f["license_no"].strip()))
                db.execute("COMMIT")
            except psycopg.IntegrityError:
                db.execute("ROLLBACK")
                flash("Email 或駕照號碼已被使用", "error")
                return render_template("register.html")
            session["registration_complete"] = True
            session["registered_email"] = f.get("email", "")
            return redirect(url_for("register"), code=303)
        return render_template("register.html", registration_complete=session.pop("registration_complete", False))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            db = dbm.get_db()
            role = request.form.get("role")
            u = db.execute("SELECT * FROM app_user WHERE email=%s", (request.form["email"],)).fetchone()
            if (u and role in ("passenger", "driver")
                    and check_password_hash(u["password"], request.form["password"])
                    and db.execute(f"SELECT 1 FROM {role} WHERE user_id=%s", (u["user_id"],)).fetchone()):
                session.clear()
                session.update(user_id=u["user_id"], role=role, name=u["name"])
                return redirect(url_for(role))
            flash("帳號、密碼或身分錯誤", "error")
        return render_template("login.html", registered_email=session.pop("registered_email", ""))

    ROLE_LABEL = {"passenger": "乘客", "driver": "司機"}

    @app.context_processor
    def role_switch():
        role = session.get("role")
        if "user_id" not in session or role not in ROLE_LABEL:
            return {}
        other = "driver" if role == "passenger" else "passenger"
        has_other = dbm.get_db().execute(
            f"SELECT 1 FROM {other} WHERE user_id=%s", (session["user_id"],)).fetchone()
        return {"switch_role": other, "switch_role_label": ROLE_LABEL[other]} if has_other else {}

    @app.route("/switch-role", methods=["POST"])
    def switch_role():
        role = session.get("role")
        if "user_id" not in session or role not in ROLE_LABEL:
            return redirect(url_for("login"))
        db, uid = dbm.get_db(), session["user_id"]
        other = "driver" if role == "passenger" else "passenger"
        if not db.execute(f"SELECT 1 FROM {other} WHERE user_id=%s", (uid,)).fetchone():
            flash(f"此帳號未註冊{ROLE_LABEL[other]}身分", "error")
            return redirect(url_for(role))
        if role == "passenger" and svc.active_request(db, uid):
            flash("叫車或行程進行中，完成或取消後才能切換身分", "error")
            return redirect(url_for(role))
        if role == "driver":
            status = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()["status"]
            if status == "busy":
                flash("行程進行中，完成後才能切換身分", "error")
                return redirect(url_for(role))
            if status == "available":
                svc.set_driver_status(db, locations, uid, "offline")
        session["role"] = other
        flash(f"已切換為{ROLE_LABEL[other]}身分", "ok")
        return redirect(url_for(other))

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    def history_summary(history, reviews):
        """Numbers for the history pages' summary cards: completed fares and received ratings."""
        scores = [g["score"] for g in reviews]
        return {"average": sum(scores) / len(scores) if scores else None, "reviews": len(scores),
                "earnings": sum(h["fare"] or 0 for h in history if h["category"] == "completed"),
                "distribution": [(n, scores.count(n)) for n in range(5, 0, -1)]}

    def add_ride_locations(history):
        names_by_point = {coords: name for name, coords in PLACES.items()}
        for record in history:
            for point in ("pickup", "destination"):
                lat = record[f"{point}_latitude"]
                lng = record[f"{point}_longitude"]
                name = names_by_point.get((float(lat), float(lng)))
                record[f"{point}_label"] = name or f"{lat:.6f}, {lng:.6f}"
                record[f"{point}_short"] = name or "地圖選點"

    # ---------- passenger ----------
    @app.route("/passenger")
    @login_required("passenger")
    def passenger():
        db, uid = dbm.get_db(), session["user_id"]
        active = svc.active_request(db, uid)
        if active and active["status"] == "pending":
            svc.expire_stale_dispatch(db, locations, active["request_id"])
            active = svc.active_request(db, uid)
        if active is None and (rid := request.args.get("ride", type=int)) is not None:
            active = db.execute(
                """SELECT * FROM ride_request
                   WHERE request_id=%s AND passenger_id=%s AND status='unavailable'""",
                (rid, uid)).fetchone()
        info = None
        if active:
            info = {"req": active}
            info["notified"] = db.execute(
                "SELECT COUNT(*) AS n FROM dispatch_notification WHERE request_id=%s",
                (active["request_id"],)).fetchone()["n"]
            info["trip"] = db.execute(
                """SELECT t.*, u.name AS driver_name, u.phone_number AS driver_phone,
                           v.brand, v.model, v.color,
                           (SELECT payment_type FROM payment
                            WHERE trip_id = t.trip_id AND payment_status = 'succeeded'
                            ORDER BY payment_id DESC LIMIT 1) AS paid_with
                   FROM trip t JOIN app_user u ON u.user_id = t.driver_id
                   JOIN vehicle v ON v.license_plate = t.license_plate
                   WHERE t.request_id=%s""", (active["request_id"],)).fetchone()
        map_data = None
        if active:
            r = active
            map_data = {"pickup": [float(r["pickup_latitude"]), float(r["pickup_longitude"])],
                        "dest": [float(r["destination_latitude"]), float(r["destination_longitude"])]}
            t = info["trip"]
            if t and (position := locations.get(t["driver_id"])):
                map_data["driver"] = [position["latitude"], position["longitude"]]
        return render_template("passenger.html", active=info, map_data=map_data,
                               base_fare=svc.BASE_FARE, per_km=svc.PER_KM,
                               places={k: list(v) for k, v in PLACES.items()})

    def passenger_records(db, uid, rid=None):
        history = db.execute(
            """SELECT r.*, t.trip_id, t.driver_id, t.status AS trip_status, t.start_time, t.end_time,
                      t.fare, t.license_plate, u.name AS driver_name, v.brand, v.model, v.color,
                      p.payment_status, p.payment_time, p.payment_type,
                      given.score AS given_score, given.comment AS given_comment,
                      received.score AS received_score, received.comment AS received_comment
               FROM ride_request r LEFT JOIN trip t ON t.request_id=r.request_id
               LEFT JOIN app_user u ON u.user_id=t.driver_id
               LEFT JOIN vehicle v ON v.license_plate=t.license_plate
               LEFT JOIN LATERAL (
                   SELECT payment_status, payment_time, payment_type FROM payment
                   WHERE trip_id=t.trip_id ORDER BY payment_id DESC LIMIT 1
               ) p ON TRUE
               LEFT JOIN rating given ON given.trip_id=t.trip_id AND given.type='passenger'
               LEFT JOIN rating received ON received.trip_id=t.trip_id AND received.type='driver'
               WHERE r.passenger_id=%s AND r.request_id=COALESCE(%s, r.request_id)
               ORDER BY r.request_id DESC""", (uid, rid)).fetchall()
        add_ride_locations(history)
        return history

    @app.get("/passenger/history")
    @login_required("passenger")
    def passenger_history():
        db, uid = dbm.get_db(), session["user_id"]
        history = passenger_records(db, uid)
        for h in history:
            h["category"] = record_category(h["trip_status"] or h["status"])
            h["needs_rating"] = h["category"] == "completed" and h["given_score"] is None
        counts = {key: sum(h["category"] == key for h in history) for key in ("completed", "cancelled", "failed")}
        counts.update(all=len(history), todo=sum(h["needs_rating"] for h in history))
        # Ratings drivers gave this passenger (type 'driver' = written by the driver)
        reviews = db.execute(
            """SELECT g.*, t.request_id, u.name AS reviewer_name FROM rating g JOIN trip t USING(trip_id)
               JOIN ride_request r USING(request_id) JOIN app_user u ON u.user_id=t.driver_id
               WHERE r.passenger_id=%s AND g.type='driver' ORDER BY g.created_at DESC""",
            (uid,)).fetchall()
        for g in reviews:
            g["url"] = url_for("passenger_history_detail", rid=g["request_id"], back="reviews")
        return render_template("passenger_history.html", groups=group_by_day(history, "request_time"),
                               counts=counts, reviews=reviews, summary=history_summary(history, reviews),
                               view="reviews" if request.args.get("view") == "reviews" else "trips")

    @app.get("/passenger/history/<int:rid>")
    @login_required("passenger")
    def passenger_history_detail(rid):
        db = dbm.get_db()
        history = passenger_records(db, session["user_id"], rid)
        if not history:
            abort(404)
        record = history[0]
        average = None
        if record["driver_id"] is not None:
            average = db.execute(
                """SELECT AVG(g.score) AS score FROM rating g JOIN trip t USING(trip_id)
                   WHERE t.driver_id=%s AND g.type='passenger'""", (record["driver_id"],)).fetchone()["score"]
        payments = []
        if record["trip_id"] is not None:
            payments = db.execute("SELECT * FROM payment WHERE trip_id=%s ORDER BY payment_id",
                                  (record["trip_id"],)).fetchall()
        return render_template("passenger_history_detail.html", record=record, payments=payments,
                               driver_average=average,
                               duration_minutes=minutes_between(record["start_time"], record["end_time"]))

    @app.post("/passenger/request")
    @login_required("passenger")
    def p_request():
        def go():
            plat, plng = place("pickup")
            dlat, dlng = place("dest")
            return svc.create_request(dbm.get_db(), locations, session["user_id"], plat, plng, dlat, dlng,
                                      search_id=request.form.get("search_id"))
        rid = guarded(go)
        return redirect(url_for("passenger", ride=rid))

    @app.post("/passenger/cancel/<int:rid>")
    @login_required("passenger")
    def p_cancel(rid):
        guarded(svc.cancel_request, dbm.get_db(), session["user_id"], rid)
        return redirect(url_for("passenger"))

    @app.post("/passenger/rate/<int:tid>")
    @login_required("passenger")
    def p_rate(tid):
        db, uid = dbm.get_db(), session["user_id"]
        guarded(svc.rate, db, uid, "passenger", tid,
                int(request.form.get("score", 0)), request.form.get("comment", ""))
        return redirect(passenger_record_url(db, uid, tid))

    def passenger_record_url(db, uid, tid):
        record = db.execute(
            """SELECT r.request_id FROM trip t JOIN ride_request r USING(request_id)
               WHERE t.trip_id=%s AND r.passenger_id=%s""", (tid, uid)).fetchone()
        if record is None:
            return url_for("passenger_history")
        return url_for("passenger_history_detail", rid=record["request_id"])

    # ---------- driver ----------
    @app.route("/driver")
    @login_required("driver")
    def driver():
        db, uid = dbm.get_db(), session["user_id"]
        svc.expire_driver_offers(db, locations, uid)
        me = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()
        loc = locations.get(uid)
        vehicle = db.execute(
            "SELECT license_plate, brand, model, color FROM vehicle WHERE driver_id=%s AND is_in_use AND deleted_at IS NULL",
            (uid,)).fetchone()
        offers = db.execute(
            """SELECT r.*, n.notified_at, u.name AS passenger_name,
                      GREATEST(0, CEIL(%s - EXTRACT(EPOCH FROM LOCALTIMESTAMP(0) - n.notified_at)))::int AS seconds_left
               FROM dispatch_notification n JOIN ride_request r USING(request_id)
               JOIN app_user u ON u.user_id = r.passenger_id
               WHERE n.driver_id=%s AND n.response_status='pending' AND r.status='pending'
               ORDER BY n.notified_at""", (svc.DISPATCH_TIMEOUT, uid)).fetchall()
        current = db.execute(
            """SELECT t.trip_id, t.status, t.fare, r.passenger_id, r.pickup_latitude, r.pickup_longitude,
                      r.destination_latitude, r.destination_longitude,
                      u.name AS passenger_name, u.phone_number AS passenger_phone
               FROM trip t JOIN ride_request r USING(request_id)
               JOIN app_user u ON u.user_id = r.passenger_id
               WHERE t.driver_id=%s AND t.status IN ('assigned','arrived','ongoing')""",
            (uid,)).fetchone()
        rides = [current] if current else offers
        add_ride_locations(rides)
        if rides:
            ratings = db.execute(
                """SELECT r.passenger_id, AVG(g.score) AS score
                   FROM rating g JOIN trip t USING(trip_id) JOIN ride_request r USING(request_id)
                   WHERE g.type='driver' AND r.passenger_id=ANY(%s)
                   GROUP BY r.passenger_id""", (sorted({r["passenger_id"] for r in rides}),)).fetchall()
            scores = {row["passenger_id"]: row["score"] for row in ratings}
            for ride in rides:
                ride["passenger_rating"] = scores.get(ride["passenger_id"])
        ll = lambda r, p: [float(r[p + "_latitude"]), float(r[p + "_longitude"])]
        offers_js = [{"id": o["request_id"], "pickup": ll(o, "pickup"), "dest": ll(o, "destination")}
                     for o in offers]
        trip_js = ({"status": current["status"], "pickup": ll(current, "pickup"),
                    "dest": ll(current, "destination")} if current else None)
        return render_template("driver.html", offers_js=offers_js, trip_js=trip_js, me=me,
                               loc=loc, vehicle=vehicle, offers=offers, current=current,
                               driver_status=me["status"], location_ttl=locations.ttl_seconds)

    def driver_records(db, uid, tid=None):
        history = db.execute(
            """SELECT t.*, r.request_time, r.pickup_latitude, r.pickup_longitude, r.destination_latitude,
                      r.destination_longitude, r.estimated_fare, r.passenger_id,
                      u.name AS passenger_name, v.brand, v.model, v.color,
                      p.payment_status, p.payment_time, p.payment_type,
                      given.score AS given_score, given.comment AS given_comment,
                      received.score AS received_score, received.comment AS received_comment
               FROM trip t JOIN ride_request r USING(request_id)
               JOIN app_user u ON u.user_id=r.passenger_id
               LEFT JOIN vehicle v ON v.license_plate=t.license_plate
               LEFT JOIN LATERAL (
                   SELECT payment_status, payment_time, payment_type FROM payment
                   WHERE trip_id=t.trip_id ORDER BY payment_id DESC LIMIT 1
               ) p ON TRUE
               LEFT JOIN rating given ON given.trip_id=t.trip_id AND given.type='driver'
               LEFT JOIN rating received ON received.trip_id=t.trip_id AND received.type='passenger'
               WHERE t.driver_id=%s AND t.trip_id=COALESCE(%s, t.trip_id)
               ORDER BY r.request_time DESC, t.trip_id DESC""", (uid, tid)).fetchall()
        add_ride_locations(history)
        for t in history:
            t["trip_status"] = t["status"]
            t["category"] = record_category(t["status"])
            t["needs_rating"] = t["category"] == "completed" and t["given_score"] is None
            t["duration"] = minutes_between(t["start_time"], t["end_time"])
        return history

    @app.get("/driver/history/<int:tid>")
    @login_required("driver")
    def driver_history_detail(tid):
        db, uid = dbm.get_db(), session["user_id"]
        history = driver_records(db, uid, tid)
        if not history:
            abort(404)
        record = history[0]
        me = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()
        average = db.execute(
            """SELECT AVG(g.score) AS score FROM rating g JOIN trip t USING(trip_id)
               JOIN ride_request r USING(request_id)
               WHERE r.passenger_id=%s AND g.type='driver'""", (record["passenger_id"],)).fetchone()["score"]
        payments = db.execute("SELECT * FROM payment WHERE trip_id=%s ORDER BY payment_id", (tid,)).fetchall()
        return render_template("driver_history_detail.html", record=record, payments=payments,
                               passenger_average=average, driver_status=me["status"],
                               duration_minutes=record["duration"])

    @app.get("/driver/history")
    @login_required("driver")
    def driver_history():
        db, uid = dbm.get_db(), session["user_id"]
        me = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()
        history = driver_records(db, uid)
        reviews = db.execute(
            """SELECT g.*, u.name AS reviewer_name FROM rating g JOIN trip t USING(trip_id)
               JOIN ride_request r USING(request_id) JOIN app_user u ON u.user_id=r.passenger_id
               WHERE t.driver_id=%s AND g.type='passenger' ORDER BY g.created_at DESC""",
            (uid,)).fetchall()
        counts = {"all": len(history), "completed": sum(t["category"] == "completed" for t in history),
                  "cancelled": sum(t["category"] == "cancelled" for t in history),
                  "todo": sum(t["needs_rating"] for t in history)}
        summary = history_summary(history, reviews)
        for g in reviews:
            g["url"] = url_for("driver_history_detail", tid=g["trip_id"], back="reviews")
        return render_template("driver_history.html", groups=group_by_day(history, "request_time"),
                               counts=counts, reviews=reviews, summary=summary, driver_status=me["status"],
                               view="reviews" if request.args.get("view") == "reviews" else "trips")

    @app.get("/driver/vehicles")
    @login_required("driver")
    def driver_vehicles():
        return render_driver_vehicles()

    def render_driver_vehicles(add_values=None, add_errors=None):
        db, uid = dbm.get_db(), session["user_id"]
        vehicles = db.execute(
            "SELECT * FROM vehicle WHERE driver_id=%s AND deleted_at IS NULL ORDER BY is_in_use DESC, license_plate",
            (uid,)).fetchall()
        edit_plate = request.args.get("edit")
        editing = next((vehicle for vehicle in vehicles if vehicle["license_plate"] == edit_plate), None)
        me = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()
        return render_template("driver_vehicles.html", vehicles=vehicles, editing=editing, busy=me["status"] == "busy",
                               add_values=add_values or {}, add_errors=add_errors or {}, driver_status=me["status"])

    @app.post("/driver/status")
    @login_required("driver")
    def d_status():
        guarded(svc.set_driver_status, dbm.get_db(), locations, session["user_id"], request.form.get("to"))
        return redirect(url_for("driver"))

    @app.post("/driver/vehicle")
    @login_required("driver")
    def d_vehicle_add():
        plate = request.form.get("plate", "").strip().upper()
        brand, model, color, errors = vehicle_form_fields()
        if not plate:
            errors["plate"] = "請填寫這個欄位。"
        elif not 3 <= len(plate) <= 15 or not re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)?", plate):
            errors["plate"] = "請輸入有效的車牌號碼，例如 ABC-1234。"
        if errors:
            return render_driver_vehicles(request.form, errors)
        db = dbm.get_db()
        duplicate_message = "這個車牌號碼已登記。"
        if db.execute("SELECT 1 FROM vehicle WHERE UPPER(BTRIM(license_plate))=%s", (plate,)).fetchone():
            return render_driver_vehicles(request.form, {"plate": duplicate_message})
        try:
            svc.add_vehicle(db, session["user_id"], plate, brand, model, color)
        except psycopg.errors.UniqueViolation:
            return render_driver_vehicles(request.form, {"plate": duplicate_message})
        return redirect(url_for("driver_vehicles"))

    def vehicle_form_fields():
        brand = request.form.get("brand", "").strip()
        model = request.form.get("model", "").strip()
        selection = request.form.get("color", "").strip()
        custom_color = request.form.get("custom_color", "").strip()
        uses_custom = selection in ("", "__custom__")
        color = custom_color if uses_custom else selection
        color_field = "custom_color" if uses_custom else "color"
        errors = {}
        for name, value in (("brand", brand), ("model", model)):
            if not value:
                errors[name] = "請填寫這個欄位。"
            elif len(value) > 50:
                errors[name] = "最多可輸入 50 字。"
        if not color:
            if selection == "__custom__":
                errors["custom_color"] = "請填寫自訂顏色。"
            else:
                errors["color"] = "請選擇顏色。"
        elif len(color) > 30:
            errors[color_field] = "顏色名稱最多可輸入 30 字。"
        elif re.match(r"#|(?:rgba?|hsla?)\s*\(", color, re.IGNORECASE):
            errors[color_field] = "請輸入顏色名稱，例如深灰色。"
        return brand, model, color, errors

    @app.post("/driver/vehicle/<plate>/use")
    @login_required("driver")
    def d_vehicle_use(plate):
        guarded(svc.use_vehicle, dbm.get_db(), session["user_id"], plate)
        return redirect(url_for("driver_vehicles"))

    @app.post("/driver/vehicle/<plate>/delete")
    @login_required("driver")
    def d_vehicle_delete(plate):
        guarded(svc.delete_vehicle, dbm.get_db(), session["user_id"], plate)
        return redirect(url_for("driver_vehicles"))

    @app.post("/driver/vehicle/<plate>")
    @login_required("driver")
    def d_vehicle_edit(plate):
        brand, model, color, errors = vehicle_form_fields()
        if errors:
            flash(" ".join(dict.fromkeys(errors.values())), "error")
            return redirect(url_for("driver_vehicles", edit=plate))
        updated = dbm.get_db().execute(
            "UPDATE vehicle SET brand=%s, model=%s, color=%s WHERE license_plate=%s AND driver_id=%s AND deleted_at IS NULL",
            (brand, model, color, plate, session["user_id"]))
        if not updated.rowcount:
            flash("請選擇您自己的車輛。", "error")
        return redirect(url_for("driver_vehicles"))

    @app.post("/driver/respond/<int:rid>")
    @login_required("driver")
    def d_respond(rid):
        accept = request.form.get("action") == "accept"
        guarded(svc.expire_stale_dispatch, dbm.get_db(), locations, rid)
        guarded(svc.respond, dbm.get_db(), locations, session["user_id"], rid, accept,
                request.form.get("plate"))
        return redirect(url_for("driver"))

    @app.post("/driver/trip/<int:tid>/advance")
    @login_required("driver")
    def d_advance(tid):
        guarded(svc.advance_trip, dbm.get_db(), session["user_id"], tid)
        return redirect(url_for("driver"))

    @app.post("/driver/rate/<int:tid>")
    @login_required("driver")
    def d_rate(tid):
        guarded(svc.rate, dbm.get_db(), session["user_id"], "driver", tid,
                int(request.form.get("score", 0)), request.form.get("comment", ""))
        return redirect(url_for("driver_history_detail", tid=tid))

    # ---------- JSON APIs (used by the map UI) ----------
    def json_login(role):
        if session.get("role") != role:
            abort(401)

    def latlng_args():
        try:
            lat, lng = float(request.args["lat"]), float(request.args["lng"])
            svc.check_coord(lat, lng)
            return lat, lng
        except (KeyError, ValueError, svc.ServiceError):
            abort(400)

    @app.post("/api/passenger/nearby")
    def api_passenger_nearby():
        json_login("passenger")
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
        try:
            lat, lng = float(data["lat"]), float(data["lng"])
            svc.check_coord(lat, lng)
        except (KeyError, TypeError, ValueError, OverflowError, svc.ServiceError):
            abort(400)
        db = dbm.get_db()
        pickup_h3 = svc.cell(lat, lng)
        disk = set(svc.h3.grid_disk(pickup_h3, svc.MAX_RINGS))
        count = sum(driver_cell in disk for driver_cell in svc.available_driver_cells(db, locations).values())
        search_id = analytics.record(
            db, "availability_searched", passenger_id=session["user_id"],
            pickup_h3=pickup_h3, search_radius=svc.MAX_RINGS, candidate_count=count,
        )
        return {"search_id": search_id, "candidate_count": count}

    @app.get("/api/hexes")
    def api_hexes():
        """The 37 H3 cells (rings 0..3) around a point, as polygons for the map."""
        json_login("passenger")
        lat, lng = latlng_args()
        center = svc.cell(lat, lng)
        cells = [{"ring": svc.h3.grid_distance(center, c),
                  "boundary": [list(p) for p in svc.h3.cell_to_boundary(c)]}
                 for c in svc.h3.grid_disk(center, svc.MAX_RINGS)]
        return {"cells": cells}

    @app.get("/api/passenger/state")
    def api_passenger_state():
        json_login("passenger")
        db, uid = dbm.get_db(), session["user_id"]
        pending = db.execute("SELECT request_id FROM ride_request WHERE passenger_id=%s AND status='pending'",
                             (uid,)).fetchone()
        if pending:
            svc.expire_stale_dispatch(db, locations, pending["request_id"])
        last = db.execute(
            """SELECT r.request_id, r.status, t.status AS ts, t.driver_id,
                       (SELECT COUNT(*) FROM dispatch_notification n WHERE n.request_id=r.request_id) AS n
               FROM ride_request r LEFT JOIN trip t ON t.request_id=r.request_id
               WHERE r.passenger_id=%s ORDER BY r.request_id DESC LIMIT 1""", (uid,)).fetchone()
        if not last:
            return {"sig": "none", "driver": None}
        drv = None
        if last["ts"] in ("assigned", "arrived", "ongoing"):
            if position := locations.get(last["driver_id"]):
                drv = [position["latitude"], position["longitude"]]
        return {"sig": f'{last["request_id"]}:{last["status"]}:{last["ts"]}:{last["n"]}', "driver": drv}

    @app.get("/api/driver/state")
    def api_driver_state():
        json_login("driver")
        db, uid = dbm.get_db(), session["user_id"]
        svc.expire_driver_offers(db, locations, uid)
        me = db.execute("SELECT status FROM driver WHERE user_id=%s", (uid,)).fetchone()
        offers = db.execute(
            """SELECT n.request_id FROM dispatch_notification n JOIN ride_request r USING(request_id)
               WHERE n.driver_id=%s AND n.response_status='pending' AND r.status='pending'
               ORDER BY 1""", (uid,)).fetchall()
        t = db.execute("""SELECT trip_id, status FROM trip WHERE driver_id=%s
                          AND status IN ('assigned','arrived','ongoing')""", (uid,)).fetchone()
        sig = f'{me["status"]}|{",".join(str(o["request_id"]) for o in offers)}|' +               (f'{t["trip_id"]}:{t["status"]}' if t else "")
        return {"sig": sig}

    @app.post("/api/driver/location")
    def api_driver_location():
        json_login("driver")
        data = request.get_json(silent=True) or {}
        try:
            svc.update_location(dbm.get_db(), locations, session["user_id"], float(data["lat"]), float(data["lng"]))
        except (KeyError, TypeError, ValueError):
            return {"ok": False, "error": "bad coordinates"}, 400
        except svc.ServiceError as e:
            return {"ok": False, "error": str(e)}, 400
        return {"ok": True}

    return app
