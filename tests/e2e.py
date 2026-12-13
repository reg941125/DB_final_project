"""End-to-end check against PostgreSQL and Redis (resets demo data first)."""
import re
from app import create_app, db as dbm
from seed import reset_demo

app = create_app()
reset_demo(app)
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
check("driver status follows the driver between pages",
      all('driver-status-badge available">接單中' in d2.get(path).get_data(as_text=True)
          for path in ("/driver", "/driver/vehicles", "/driver/history")))
added = post(d2, "/driver/vehicle", plate=" car-2000 ", brand=" Toyota ", model="Corolla Cross",
             color="__custom__", custom_color=" 奶油白 ")
check("vehicle addition accepts a custom color selected through Other and normalizes the plate",
      "CAR-2000" in added and 'class="flash ok"' not in added
      and q("SELECT color FROM vehicle WHERE license_plate='CAR-2000'")[0]["color"] == "奶油白")
duplicate = post(d2, "/driver/vehicle", plate="car-2000", brand="Toyota", model="Corolla Cross", color="白色")
check("duplicate plates show an inline error and preserve form inputs",
      'id="vehicle-plate-error" aria-live="polite">這個車牌號碼已登記。' in duplicate
      and 'name="model" value="Corolla Cross"' in duplicate and 'class="flash error"' not in duplicate)
blank = post(d2, "/driver/vehicle", plate="CAR-2001", brand="  ", model="Corolla Cross", color="白色")
check("whitespace-only fields show an inline error",
      'id="vehicle-brand-error" aria-live="polite">請填寫這個欄位。' in blank)
check("custom color is stored as a name without a success banner",
      'class="flash ok"' not in post(d2, "/driver/vehicle/CAR-2000", brand="Toyota", model="Corolla Cross",
                                     color="__custom__", custom_color=" 珍珠白 ")
      and q("SELECT color FROM vehicle WHERE license_plate='CAR-2000'")[0]["color"] == "珍珠白")
check("adding a second vehicle keeps the current selection",
      not q("SELECT is_in_use FROM vehicle WHERE license_plate='CAR-2000'")[0]["is_in_use"])
vehicles_page = post(d2, "/driver/vehicle/CAR-2000/use")
check("vehicle cards show exactly one selected vehicle",
      all(label in vehicles_page for label in ("車牌號碼", "車輛廠牌", "車輛型號", "車輛顏色"))
      and vehicles_page.count("vehicle-card is-in-use") == 1 and 'class="flash ok"' not in vehicles_page
      and q("SELECT is_in_use FROM vehicle WHERE license_plate='CAR-2000'")[0]["is_in_use"]
      and not q("SELECT is_in_use FROM vehicle WHERE license_plate='DEF-5678'")[0]["is_in_use"])
check("cannot select a different driver's vehicle",
      "請選擇您自己的車輛" in post(d2, "/driver/vehicle/ABC-1234/use"))
post(d2, "/driver/vehicle", plate="CAR-2002", brand="Toyota", model="Altis", color="白色")
check("only the owner can delete a spare vehicle",
      "請選擇您自己的車輛" in post(d1, "/driver/vehicle/CAR-2002/delete")
      and bool(q("SELECT 1 FROM vehicle WHERE license_plate='CAR-2002'")))
check("the selected vehicle cannot be deleted",
      "請先切換車輛" in post(d2, "/driver/vehicle/CAR-2000/delete")
      and bool(q("SELECT 1 FROM vehicle WHERE license_plate='CAR-2000'")))
deleted_page = post(d2, "/driver/vehicle/CAR-2002/delete")
check("deleting a spare vehicle hides it and retains its database row",
      "CAR-2002" not in deleted_page
      and q("SELECT deleted_at FROM vehicle WHERE license_plate='CAR-2002'")[0]["deleted_at"] is not None)
check("a deleted vehicle cannot be selected or edited",
      "請選擇您自己的車輛" in post(d2, "/driver/vehicle/CAR-2002/use")
      and "請選擇您自己的車輛" in post(d2, "/driver/vehicle/CAR-2002", brand="Toyota", model="Other", color="白色"))

# request: d1,d2 near NTU; d3 near 101 (far)
page = post(alice, "/passenger/request", pickup_place="台大正門", dest_place="台北 101")
rid = q("SELECT * FROM ride_request")[0]
check("request pending without a payment method column", rid["status"] == "pending" and "payment_type" not in rid)
notified = {r["driver_id"] for r in q("SELECT driver_id FROM dispatch_notification")}
check("notified only nearby drivers (d1,d2), not far d3", len(notified) == 2)
offer_page = d2.get("/driver").get_data(as_text=True)
check("driver offer displays the correct vehicle, stops and response actions",
      all(label in offer_page for label in ("新叫車通知", "CAR-2000", "Corolla Cross", "台大正門",
                                             "台北 101", "拒絕訂單", "接受訂單")))
check("duplicate active request blocked", "尚未完成" in post(alice, "/passenger/request", pickup_place="台大正門", dest_place="台北 101"))

# d1 rejects, d2 accepts, then d1 cannot respond
post(d1, f"/driver/respond/{rid['request_id']}", action="reject")
check("cannot accept with a nonselected vehicle",
      "使用中的車輛已變更" in post(d2, f"/driver/respond/{rid['request_id']}", action="accept", plate="DEF-5678"))
tid_page = post(d2, f"/driver/respond/{rid['request_id']}", action="accept", plate="CAR-2000"); print("  resp flash:", re.findall(r"class=\"flash[^>]*>([^<]*)", tid_page))
trip = q("SELECT * FROM trip")[0]
check("trip created assigned to the selected vehicle", trip["status"] == "assigned" and trip["license_plate"] == "CAR-2000")
check("a cash trip is not charged when matched", not q("SELECT 1 FROM payment WHERE trip_id=%s", trip["trip_id"]))
check("request matched", q("SELECT status FROM ride_request")[0]["status"] == "matched")
check("d2 busy", q("SELECT status FROM driver WHERE license_no='L-0002'")[0]["status"] == "busy")
check("driver trip replaces the notifications and shows the next action",
      all(label in tid_page for label in ("目前行程", "執行行程中", "確認已抵達", "台北 101"))
      and "新叫車通知" not in tid_page)
check("cannot switch vehicles during a trip", "完成後才能切換車輛" in post(d2, "/driver/vehicle/DEF-5678/use"))
check("late accept by d1 rejected", "已無法回應" in post(d1, f"/driver/respond/{rid['request_id']}", action="accept", plate="ABC-1234"))
check("only one trip", len(q("SELECT 1 FROM trip")) == 1)

# lifecycle
for expect in ("arrived", "ongoing", "completed"):
    post(d2, f"/driver/trip/{trip['trip_id']}/advance")
    check(f"trip -> {expect}", q("SELECT status FROM trip")[0]["status"] == expect)
check("d2 available again", q("SELECT status FROM driver WHERE license_no='L-0002'")[0]["status"] == "available")
post(d2, "/driver/vehicle/DEF-5678/use")
deleted_page = post(d2, "/driver/vehicle/CAR-2000/delete")
check("a spare vehicle can be removed without losing trip history",
      "CAR-2000" not in deleted_page
      and q("SELECT deleted_at FROM vehicle WHERE license_plate='CAR-2000'")[0]["deleted_at"] is not None
      and q("SELECT license_plate FROM trip WHERE trip_id=%s", trip["trip_id"])[0]["license_plate"] == "CAR-2000")
check("cancel after completion refused", "無法取消" in post(alice, f"/passenger/cancel/{rid['request_id']}"))

# pay / rate
detail_url = f"/passenger/history/{rid['request_id']}"
history = alice.get("/passenger/history").get_data(as_text=True)
check("passenger list links to a detail page and displays time without seconds",
      f'href="{detail_url}"' in history and 'id="panel-payments"' in history
      and re.search(r'<time datetime="[^"]+">\d{2}:\d{2}</time>', history) is not None)
check("another passenger cannot view trip details", bob.get(detail_url).status_code == 404)
cash_rows = q("SELECT payment_status, payment_type, amount FROM payment WHERE trip_id=%s", trip["trip_id"])
check("a cash trip is marked paid automatically when completed",
      [(r["payment_status"], r["payment_type"], r["amount"]) for r in cash_rows] == [("succeeded", "cash", trip["fare"])])
check("manual payment is no longer offered", alice.post(f"/passenger/pay/{trip['trip_id']}").status_code == 404)
paid_detail = alice.get(detail_url).get_data(as_text=True)
check("ride details show the cash payment", "現金" in paid_detail and "已付款" in paid_detail and "收款" in paid_detail)
post(alice, f"/passenger/rate/{trip['trip_id']}", score="5", comment="很棒")
driver_history = post(d2, f"/driver/rate/{trip['trip_id']}", score="4", comment="ok")
check("driver rating returns to trip history with route and passenger review",
      'href="/driver" aria-label="回首頁"' in driver_history and "已評價" in driver_history
      and "台大正門" in driver_history and "台北 101" in driver_history and "很棒" in driver_history)
check("driver history is restricted to drivers", alice.get("/driver/history").location == "/login")
check("2 ratings", len(q("SELECT 1 FROM rating")) == 2)
detail = alice.get(detail_url).get_data(as_text=True)
check("ride details show all sections, the assigned vehicle and both ratings",
      all(label in detail for label in ("行程資訊", "司機與車輛資訊", "付款資訊", "行程評價", "行程時間",
                                       "CAR-2000", "Corolla Cross", "台大正門", "台北 101", "很棒", "ok")))
check("duplicate rating refused", "評價過" in post(alice, f"/passenger/rate/{trip['trip_id']}", score="1", comment=""))
check("bob cannot rate alice's trip", "僅能評價" in post(bob, f"/passenger/rate/{trip['trip_id']}", score="1", comment=""))
driver_home = d2.get("/driver").get_data(as_text=True)
check("driver status card omits license and average rating", "駕照" not in driver_home and "平均評分" not in driver_home)

# cancel while matched
post(bob, "/passenger/request", pickup_place="台大正門", dest_place="公館捷運站")
r2 = q("SELECT * FROM ride_request ORDER BY request_id DESC")[0]
post(d1, f"/driver/respond/{r2['request_id']}", action="accept", plate="ABC-1234") if q("SELECT 1 FROM dispatch_notification WHERE request_id=%s AND driver_id=(SELECT user_id FROM driver WHERE license_no='L-0001')", r2["request_id"]) else None
post(d2, f"/driver/respond/{r2['request_id']}", action="accept", plate="DEF-5678") if q("SELECT 1 FROM ride_request WHERE request_id=%s AND status='pending'", r2["request_id"]) else None
card_trip = q("SELECT trip_id, fare FROM trip WHERE request_id=%s", r2["request_id"])[0]
check("matching does not create a payment", not q("SELECT 1 FROM payment WHERE trip_id=%s", card_trip["trip_id"]))
with dbm.connect(app.config["DATABASE_URL"]) as conn:
    conn.execute("ALTER TABLE ride_request ADD COLUMN payment_type VARCHAR(20) DEFAULT 'card'")
    conn.execute(
        "INSERT INTO payment(trip_id, payment_time, amount, payment_status, payment_type) "
        "VALUES (%s, LOCALTIMESTAMP(0), %s, 'succeeded', 'card')",
        (card_trip["trip_id"], card_trip["fare"]),
    )
dbm.remove_request_payment_type(app.config["DATABASE_URL"])
dbm.remove_request_payment_type(app.config["DATABASE_URL"])
check("migration removes the old column and preserves historical payments",
      "payment_type" not in q("SELECT * FROM ride_request WHERE request_id=%s", r2["request_id"])[0]
      and q("SELECT payment_type FROM payment WHERE trip_id=%s", card_trip["trip_id"])[0]["payment_type"] == "card")
post(bob, f"/passenger/cancel/{r2['request_id']}")
check("cancelling a charged card trip records a refund and keeps the charge",
      [r["payment_status"] for r in q("SELECT * FROM payment WHERE trip_id=%s ORDER BY payment_id", card_trip["trip_id"])]
      == ["succeeded", "refunded"])
check("refund appears in the payment history",
      "信用卡 · 已退款" in bob.get("/passenger/history").get_data(as_text=True))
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
