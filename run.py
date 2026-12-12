"""Usage:
    python run.py            # start the web app (initializes PostgreSQL if needed)
    python run.py --reset    # drop and recreate the DB with demo data, then start
"""
import sys

from app import create_app


if __name__ == "__main__":
    app = create_app()
    if "--reset" in sys.argv:
        from seed import reset_demo
        reset_demo(app)
        print("Database reset with demo data.")
    app.run(debug=True)
