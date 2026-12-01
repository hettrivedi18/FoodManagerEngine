import sqlite3
from datetime import date, timedelta
import random
import os



DB_PATH = os.environ.get("FOOD_DB_PATH","food_manager.db")

def get_connection():
    conn=sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS inventory (
    item_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    quantity      REAL NOT NULL,
    unit          TEXT NOT NULL,
    expiry_date   TEXT,
    reorder_threshold REAL DEFAULT 0)
    
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sales_history(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL,
    date          TEXT NOT NULL,
    quantity_sold REAL NOT NULL,
    FOREIGN KEY (item_id) REFERENCES inventory(item_id))
    """)
    
    conn.commit()
    conn.close()

def seed_sample_data():
    conn = get_connection()
    cursor = conn.cursor()

    # Start clean so this script can be run any number of times
    cursor.execute("DELETE FROM sales_history")
    cursor.execute("DELETE FROM inventory")

    rng = random.Random(42)  # fixed seed: same data every run
    today = date.today()

    def days_from_today(n):
        return str(today + timedelta(days=n))

    items = [
        ("Chicken", 50, "kg", days_from_today(7), 10),
        ("Rice", 100, "kg", None, 20),
        ("Tomatoes", 30, "kg", days_from_today(2), 5),
        ("Milk", 40, "liters", days_from_today(1), 10),
    ]

    for item in items:
        cursor.execute(
            "INSERT INTO inventory (name, quantity, unit, expiry_date, reorder_threshold) VALUES (?, ?, ?, ?, ?)",
            item
        )
        item_id = cursor.lastrowid

        # 14 days of past sales: weekends sell more than weekdays
        for i in range(1, 15):
            d = today - timedelta(days=i)
            if d.weekday() >= 5:
                quantity = rng.randint(30, 60)
            else:
                quantity = rng.randint(10, 30)
            cursor.execute(
                "INSERT INTO sales_history (item_id, date, quantity_sold) VALUES (?, ?, ?)",
                (item_id, str(d), quantity)
            )

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    seed_sample_data()
    print("Database seeded.")