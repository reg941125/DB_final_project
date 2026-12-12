"""Latest driver positions in Redis, with a TTL on each driver key."""
import json
import os
from datetime import datetime
from urllib.parse import quote

from psycopg.conninfo import conninfo_to_dict
from redis import Redis


class DriverLocations:
    @classmethod
    def from_environment(cls, database_url):
        ttl_seconds = int(os.environ.get("DRIVER_LOCATION_TTL_SECONDS", "60"))
        if ttl_seconds <= 0:
            raise ValueError("DRIVER_LOCATION_TTL_SECONDS must be a positive integer")
        return cls(
            os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"),
            conninfo_to_dict(database_url)["dbname"],
            ttl_seconds,
        )

    def __init__(self, url, database_name, ttl_seconds):
        self.client = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        self.prefix = f"ride_hailing:{quote(database_name, safe='')}:driver:location:"
        self.ttl_seconds = ttl_seconds

    def _key(self, driver_id):
        return f"{self.prefix}{driver_id}"

    def set(self, driver_id, latitude, longitude):
        location = {
            "latitude": latitude,
            "longitude": longitude,
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.client.set(self._key(driver_id), json.dumps(location), ex=self.ttl_seconds)

    def get(self, driver_id):
        value = self.client.get(self._key(driver_id))
        if value is None:
            return None
        location = json.loads(value)
        location["updated_at"] = datetime.fromisoformat(location["updated_at"])
        return location

    def coordinates_for(self, driver_ids):
        if not driver_ids:
            return {}
        values = self.client.mget([self._key(driver_id) for driver_id in driver_ids])
        return {driver_id: json.loads(value) for driver_id, value in zip(driver_ids, values)
                if value is not None}

    def clear(self):
        cursor = 0
        while True:
            cursor, keys = self.client.scan(cursor, match=self.prefix + "*", count=1000)
            if keys:
                self.client.delete(*keys)
            if cursor == 0:
                return
