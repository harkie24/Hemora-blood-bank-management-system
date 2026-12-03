from db import get_db_connection
from werkzeug.security import generate_password_hash
from getpass import getpass


def create_admin():

    print("\n========== HEMORA ADMIN SETUP ==========\n")

    username = input("Enter admin username: ").strip()

    if not username:
        print("Username cannot be empty.")
        return

    password = getpass("Enter admin password: ")
    confirm_password = getpass("Confirm admin password: ")

    if len(password) < 8:
        print("Password must contain at least 8 characters.")
        return

    if password != confirm_password:
        print("Passwords do not match.")
        return

    password_hash = generate_password_hash(password)

    connection = get_db_connection()
    cursor = connection.cursor()

    try:

        cursor.execute("""
            INSERT INTO admins (username, password_hash)
            VALUES (%s, %s)
        """, (username, password_hash))

        connection.commit()

        print("\nAdmin account created successfully!")

    except Exception as error:

        connection.rollback()
        print("\nError:", error)

    finally:

        cursor.close()
        connection.close()


if __name__ == "__main__":
    create_admin()