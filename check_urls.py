import sqlite3

conn = sqlite3.connect("data/rbi_withdrawn_circulars.db")
cur = conn.cursor()

cur.execute("SELECT count(distinct url) FROM withdrawn_circulars WHERE url != ''")
print("Total distinct non-empty URLs:", cur.fetchone()[0])

cur.execute("SELECT section, count(*), count(distinct url) FROM withdrawn_circulars WHERE url != '' GROUP BY section")
for r in cur.fetchall():
    print(r)

# Check if there are any links that are relative vs absolute, or any different patterns
cur.execute("SELECT url FROM withdrawn_circulars WHERE url != '' LIMIT 10")
for r in cur.fetchall():
    print("Sample URL:", r[0])
