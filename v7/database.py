import hashlib
import psycopg2

SUBJECTS = ["Distributed Systems", "Machine Learning", "Computer Networks",
            "Software Engineering", "Database Systems", "Cloud Computing Lab"]


def connect():
    return psycopg2.connect("postgresql://postgres:demo-local-7@db/exams", connect_timeout=2,
                            options="-c statement_timeout=2000")


def verify_code(code, roll):
    return hashlib.pbkdf2_hmac("sha256", code.encode(), roll.encode(), 120000).hex()


def seed():
    # Synthetic records only. The demo cohort shares one public access code.
    db = connect()
    with db, db.cursor() as cursor:
        cursor.execute("""CREATE TABLE IF NOT EXISTS students (
            roll text PRIMARY KEY, name text NOT NULL, code_hash text NOT NULL);
            CREATE TABLE IF NOT EXISTS marks (
            roll text REFERENCES students, subject text, score smallint CHECK(score BETWEEN 0 AND 100),
            PRIMARY KEY(roll,subject))""")
        cursor.execute("SELECT roll FROM students")
        existing = {row[0] for row in cursor.fetchall()}
        for i in range(1, 101):
            roll = f"CS{i:04}"
            if roll in existing:
                continue
            name = ["Aarav", "Diya", "Zoya", "Kabir", "Isha", "Arjun", "Meera", "Dev", "Riya", "Aditya"][(i-1)%10]
            surname = ["Rao", "Shah", "Joshi", "Das", "Nair", "Bose", "Gupta", "Singh", "Jain", "Roy"][(i-1)//10]
            cursor.execute("INSERT INTO students VALUES (%s,%s,%s)",
                           (roll, name+" "+surname, verify_code("2026", roll)))
            for j, subject in enumerate(SUBJECTS):
                score = 35 if i%13 == 0 and j == 2 else 60+(i*13+j*17)%40
                cursor.execute("INSERT INTO marks VALUES (%s,%s,%s)", (roll, subject, score))
    db.close()
