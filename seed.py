"""Demo data. All demo accounts use password 'pass1234'.
Passengers: alice@example.com, bob@example.com
Drivers:    d1@example.com ... d4@example.com  (d4 is also a passenger)
Both roles: carol@example.com
"""
from werkzeug.security import generate_password_hash

from app import db as dbm


def reset_demo(app):
    url = app.config["DATABASE_URL"]
    locations = app.extensions["driver_locations"]
    locations.clear()
    dbm.init_db(url)
    seed(url, locations)


def seed(url, locations):
    db = dbm.connect(url)
    pw = generate_password_hash("pass1234")

    def user(name, email, phone):
        return db.execute("INSERT INTO app_user(phone_number,email,name,password) VALUES (%s,%s,%s,%s) RETURNING user_id",
                          (phone, email, name, pw)).fetchone()["user_id"]

    for name, email, phone in [("Alice", "alice@example.com", "0911000001"),
                               ("Bob", "bob@example.com", "0911000002")]:
        db.execute("INSERT INTO passenger(user_id) VALUES (%s)", (user(name, email, phone),))

    # (name, email, license, plate, brand, model, color, lat, lng, status)
    drivers = [
        ("王大明", "d1@example.com", "L-0001", "ABC-1234", "Toyota", "Altis", "白", 25.0165, 121.5385, "available"),
        ("李小華", "d2@example.com", "L-0002", "DEF-5678", "Honda", "Civic", "黑", 25.0150, 121.5345, "available"),
        ("張三", "d3@example.com", "L-0003", "GHI-9012", "Nissan", "Sentra", "銀", 25.0345, 121.5650, "available"),
        ("陳四", "d4@example.com", "L-0004", "JKL-3456", "Mazda", "3", "紅", 25.0480, 121.5175, "offline"),
        ("Carol", "carol@example.com", "L-0005", "MNO-7890", "Ford", "Focus", "藍", 25.0330, 121.5430, "offline"),
    ]
    for name, email, lic, plate, brand, model, color, lat, lng, status in drivers:
        uid = user(name, email, "09220000" + lic[-2:])
        db.execute("INSERT INTO driver(user_id, license_no, status) VALUES (%s,%s,%s)", (uid, lic, status))
        db.execute("""INSERT INTO vehicle(license_plate,driver_id,brand,model,color,is_in_use)
                      VALUES (%s,%s,%s,%s,%s,TRUE)""", (plate, uid, brand, model, color))
        locations.set(uid, lat, lng)
        if name in ("陳四", "Carol"):
            db.execute("INSERT INTO passenger(user_id) VALUES (%s)", (uid,))
    db.close()


if __name__ == "__main__":
    from app import create_app
    reset_demo(create_app())
    print("seeded demo data")
