"""Sync committed events and print the MongoDB regional report."""
import argparse
import json

from dotenv import load_dotenv
from pymongo.errors import PyMongoError

from app import create_app, db
from app.analytics import mongo_collection, regional_report, sync_batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("sync", "report"))
    args = parser.parse_args()
    load_dotenv()
    app = create_app()
    try:
        with app.app_context():
            collection = mongo_collection()
            if args.command == "sync":
                collection.create_index("search_id")
                collection.create_index("request_id")
                collection.create_index([("event_type", 1), ("pickup_h3", 1)])
                with db.connect(app.config["DATABASE_URL"]) as conn:
                    total = 0
                    while count := sync_batch(conn, collection):
                        total += count
                print(f"已同步 {total} 筆事件")
            else:
                print(json.dumps(regional_report(collection), ensure_ascii=False, indent=2))
    except PyMongoError as exc:
        parser.exit(1, f"MongoDB 操作失敗（{type(exc).__name__}），請檢查連線與權限後重試。\n")


if __name__ == "__main__":
    main()
