"""Usage:
    python run.py            # start the web app (creates rideshare.db if missing)
    python run.py --reset    # drop and recreate the DB with demo data, then start
"""
import sys

from app import create_app
from app import db as dbm


if __name__ == "__main__":
    app = create_app()
    if "--reset" in sys.argv:
        dbm.init_db(app.config["DATABASE_URL"])
        from seed import seed
        seed(app.config["DATABASE_URL"])
        print("Database reset with demo data.")
    app.run(debug=True)
