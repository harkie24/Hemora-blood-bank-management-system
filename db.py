import mysql.connector

def get_db_connection():
    connection = mysql.connector.connect(
        host="127.0.0.1",
        user="root",
        password="Elon@musk7",
        database="hemora_db",
        port=3306
    )

    return connection