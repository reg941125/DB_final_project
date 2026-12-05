"""End-to-end check against the real Postgres DB (resets demo data first)."""
import re
from app import create_app, db as dbm
from seed import seed

app = create_app()
dbm.init_db(app.config["DATABASE_URL"]); seed(app.config["DATABASE_URL"])
q = lambda sql, *a: dbm.connect(app.config["DATABASE_URL"]).execute(sql, a).fetchall()

def client(email, role):
    c = app.test_client()
    r = c.post("/login", data=dict(email=email, password="pass1234", role=role))
    assert r.status_code == 302, (email, role)
    return c

def post(c, url, **d):
    r = c.post(url, data=d, follow_redirects=True)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)

def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name

alice, bob = client("alice@example.com", "passenger"), client("bob@example.com", "passenger")
d1, d2, d3 = (client(f"d{i}@example.com", "driver") for i in (1, 2, 3))
for d in (d1, d2, d3):
    post(d, "/driver/status", to="online")
check("drivers online", {r["status"] for r in q("SELECT status FROM driver WHERE license_no<>'L-0004'")} == {"available"})

# request: d1,d2 near NTU; d3 near 101 (far)
page = post(alice, "/passenger/request", pickup_place="台大正門", dest_place="台北 101")
rid = q("SELECT * FROM ride_request")[0]
check("request pending", rid["status"] == "pending")
notified = {r["driver_id"] for r in q("SELECT driver_id FROM dispatch_notification")}
check("notified only nearby drivers (d1,d2), not far d3", len(notified) == 2)
check("duplicate active request blocked", "尚未完成" in post(alice, "/passenger/request", pickup_place="台大正門", dest_place="台北 101"))

# d1 rejects, d2 accepts, then d1 cannot respond
post(d1, f"/driver/respond/{rid['request_id']}", action="reject")
tid_page = post(d2, f"/driver/respond/{rid['request_id']}", action="accept", plate="DEF-5678"); print("  resp flash:", re.findall(r"class=\"flash[^>]*>([^<]*)", tid_page))
trip = q("SELECT * FROM trip")[0]
check("trip created assigned", trip["status"] == "assigned" and trip["license_plate"] == "DEF-5678")
check("request matched", q("SELECT status FROM ride_request")[0]["status"] == "matched")
check("d2 busy", q("SELECT status FROM driver WHERE license_no='L-0002'")[0]["status"] == "busy")
check("late accept by d1 rejected", "已無法回應" in post(d1, f"/driver/respond/{rid['request_id']}", action="accept", plate="ABC-1234"))
check("only one trip", len(q("SELECT 1 FROM trip")) == 1)

# lifecycle
for expect in ("arrived", "ongoing", "completed"):
    post(d2, f"/driver/trip/{trip['trip_id']}/advance")
    check(f"trip -> {expect}", q("SELECT status FROM trip")[0]["status"] == expect)
check("d2 available again", q("SELECT status FROM driver WHERE license_no='L-0002'")[0]["status"] == "available")
check("cancel after completion refused", "無法取消" in post(alice, f"/passenger/cancel/{rid['request_id']}"))

# pay / rate
post(alice, f"/passenger/pay/{trip['trip_id']}", type="card")
check("payment succeeded", q("SELECT payment_status,amount FROM payment")[0]["payment_status"] == "succeeded")
check("double pay refused", "已付款" in post(alice, f"/passenger/pay/{trip['trip_id']}", type="cash"))
post(alice, f"/passenger/rate/{trip['trip_id']}", score="5", comment="很棒")
driver_history = post(d2, f"/driver/rate/{trip['trip_id']}", score="4", comment="ok")
check("driver rating returns to trip history with route and passenger review",
      'href="/driver" aria-label="回首頁"' in driver_history and "已評價" in driver_history
      and "台大正門" in driver_history and "台北 101" in driver_history and "很棒" in driver_history)
check("driver history is restricted to drivers", alice.get("/driver/history").location == "/login")
check("2 ratings", len(q("SELECT 1 FROM rating")) == 2)
check("duplicate rating refused", "評價過" in post(alice, f"/passenger/rate/{trip['trip_id']}", score="1", comment=""))
check("bob cannot rate alice's trip", "僅能評價" in post(bob, f"/passenger/rate/{trip['trip_id']}", score="1", comment=""))
driver_home = d2.get("/driver").get_data(as_text=True)
check("driver status card omits license and average rating", "駕照" not in driver_home and "平均評分" not in driver_home)

# cancel while matched
post(bob, "/passenger/request", pickup_place="台大正門", dest_place="公館捷運站")
r2 = q("SELECT * FROM ride_request ORDER BY request_id DESC")[0]
post(d1, f"/driver/respond/{r2['request_id']}", action="accept", plate="ABC-1234") if q("SELECT 1 FROM dispatch_notification WHERE request_id=%s AND driver_id=(SELECT user_id FROM driver WHERE license_no='L-0001')", r2["request_id"]) else None
post(d2, f"/driver/respond/{r2['request_id']}", action="accept", plate="DEF-5678") if q("SELECT 1 FROM ride_request WHERE request_id=%s AND status='pending'", r2["request_id"]) else None
post(bob, f"/passenger/cancel/{r2['request_id']}")
check("matched cancel -> request+trip cancelled", q("SELECT status FROM ride_request ORDER BY request_id DESC")[0]["status"] == "cancelled"
      and q("SELECT status FROM trip ORDER BY trip_id DESC")[0]["status"] == "cancelled")
check("drivers freed", {r["status"] for r in q("SELECT status FROM driver WHERE license_no IN ('L-0001','L-0002')")} == {"available"})

# unavailable: pickup far from everyone (南港展覽館 is >3 rings from all drivers)
no_drivers_page = post(bob, "/passenger/request", pickup_place="南港展覽館", dest_place="台北車站")
unavailable = q("SELECT request_id, status FROM ride_request ORDER BY request_id DESC")[0]
check("far pickup -> unavailable", unavailable["status"] == "unavailable")
check("unavailable request shows radar and an inline result",
      "matching-radar-sweep" in no_drivers_page and 'id="no-drivers" role="status" hidden' in no_drivers_page
      and 'id="return-to-booking" href="/passenger" hidden' in no_drivers_page
      and 'id="open-cancel-ride"' not in no_drivers_page)
check("a normal return to passenger page does not show old reminders",
      b'id="no-drivers"' not in bob.get("/passenger").data)
check("another passenger cannot see the reminder",
      b'id="no-drivers"' not in alice.get(f"/passenger?ride={unavailable['request_id']}").data)

# all-reject expands rings: pickup at 公館, d1+d2 in ring<=1; d3 (101) farther
post(bob, "/passenger/request", pickup_place="公館捷運站", dest_place="台北車站")
r3 = q("SELECT request_id FROM ride_request ORDER BY request_id DESC")[0]["request_id"]
pending_sig = bob.get("/api/passenger/state").json["sig"]
first = q("SELECT driver_id FROM dispatch_notification WHERE request_id=%s", r3)
for n in first:
    c = {q("SELECT user_id FROM driver WHERE license_no='L-0001'")[0]["user_id"]: d1,
         q("SELECT user_id FROM driver WHERE license_no='L-0002'")[0]["user_id"]: d2}.get(n["driver_id"])
    if c: post(c, f"/driver/respond/{r3}", action="reject")
after = q("SELECT driver_id FROM dispatch_notification WHERE request_id=%s", r3)
st = q("SELECT status FROM ride_request WHERE request_id=%s", r3)[0]["status"]
print("  ring expansion:", len(first), "->", len(after), "status", st)
check("no re-notify of rejecters", len(after) == len({a["driver_id"] for a in after}))
check("last rejection refreshes the pending page to the reminder",
      st == "unavailable" and bob.get("/api/passenger/state").json["sig"] != pending_sig
      and b'id="no-drivers"' in bob.get(f"/passenger?ride={r3}").data)
print("ALL DONE")
