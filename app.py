from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    Response
)

from db import get_db_connection
from decimal import Decimal, InvalidOperation
from werkzeug.security import check_password_hash
from io import StringIO
import csv
import os


# ==========================================
# FLASK CONFIGURATION
# ==========================================

app = Flask(__name__)

app.secret_key = os.environ.get(
    "FLASK_SECRET_KEY",
    "hemora-development-key-change-before-deployment"
)


# ==========================================
# ADMIN LOGIN ROUTE
# ==========================================

@app.route('/login', methods=['GET', 'POST'])
def login():

    if session.get('admin_id'):
        return redirect(url_for('dashboard'))

    if request.method == 'POST':

        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        connection = None
        cursor = None

        try:

            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)

            cursor.execute("""
                SELECT admin_id, username, password_hash
                FROM admins
                WHERE username = %s
            """, (username,))

            admin = cursor.fetchone()

            if admin and check_password_hash(
                admin['password_hash'],
                password
            ):

                session.clear()

                session['admin_id'] = admin['admin_id']
                session['admin_username'] = admin['username']

                flash("Login successful!")

                return redirect(url_for('dashboard'))

            else:
                flash("Invalid username or password.")

        except Exception:
            flash("Unable to log in. Please try again.")

        finally:

            if cursor:
                cursor.close()

            if connection:
                connection.close()

    return render_template('login.html')


# ==========================================
# ADMIN LOGOUT ROUTE
# ==========================================

@app.route('/logout', methods=['POST'])
def logout():

    session.clear()

    flash("You have been logged out.")

    return redirect(url_for('login'))


# ==========================================
# PROTECT MANAGEMENT ROUTES
# ==========================================

@app.before_request
def require_admin_login():

    allowed_endpoints = ['login', 'static']

    if request.endpoint in allowed_endpoints:
        return

    if not session.get('admin_id'):
        return redirect(url_for('login'))


# ==========================================
# DASHBOARD ROUTE
# ==========================================

@app.route('/')
def dashboard():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("SELECT * FROM blood_inventory")
        inventory = cursor.fetchall()

        cursor.execute("SELECT COUNT(*) AS total FROM donors")
        total_donors = cursor.fetchone()['total']

        cursor.execute("SELECT COUNT(*) AS total FROM donations")
        total_donations = cursor.fetchone()['total']

        cursor.execute("""
            SELECT COALESCE(SUM(available_units), 0) AS total
            FROM blood_inventory
        """)
        total_units = cursor.fetchone()['total']

        cursor.execute("""
            SELECT request_status, COUNT(*) AS total
            FROM blood_requests
            GROUP BY request_status
        """)
        request_stats = cursor.fetchall()

        request_counts = {
            row['request_status']: row['total']
            for row in request_stats
        }

        pending_requests = request_counts.get('Pending', 0)
        approved_requests = request_counts.get('Approved', 0)
        fulfilled_requests = request_counts.get('Fulfilled', 0)
        rejected_requests = request_counts.get('Rejected', 0)

        cursor.execute("""
            SELECT
                d.donor_id,
                donors.full_name,
                d.blood_group,
                d.units,
                d.donation_date,
                d.screening_status
            FROM donations d
            JOIN donors ON d.donor_id = donors.donor_id
            ORDER BY d.donation_date DESC
            LIMIT 5
        """)

        recent_donations = cursor.fetchall()

        return render_template(
            'dashboard.html',
            inventory=inventory,
            total_donors=total_donors,
            total_donations=total_donations,
            total_units=total_units,
            pending_requests=pending_requests,
            approved_requests=approved_requests,
            fulfilled_requests=fulfilled_requests,
            rejected_requests=rejected_requests,
            recent_donations=recent_donations
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# DONOR REGISTRATION ROUTE
# ==========================================

@app.route('/donors/add', methods=['GET', 'POST'])
def add_donor():

    if request.method == 'POST':

        full_name = request.form['full_name']
        email = request.form.get('email') or None
        phone = request.form['phone']
        blood_group = request.form['blood_group']
        date_of_birth = request.form.get('date_of_birth') or None
        gender = request.form.get('gender') or None
        address = request.form.get('address') or None
        city = request.form.get('city') or None

        connection = get_db_connection()
        cursor = connection.cursor()

        try:

            cursor.execute("""
                INSERT INTO donors
                (
                    full_name, email, phone, blood_group,
                    date_of_birth, gender, address, city
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                full_name, email, phone, blood_group,
                date_of_birth, gender, address, city
            ))

            connection.commit()
            flash("Donor registered successfully!")

        except Exception:
            connection.rollback()
            flash("Could not register donor. Please check the details.")

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for('add_donor'))

    return render_template('donors.html')


# ==========================================
# DONOR LIST ROUTE
# ==========================================

@app.route('/donors')
def donor_list():

    search = request.args.get('search', '').strip()
    blood_group = request.args.get('blood_group', '').strip()

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        query = "SELECT * FROM donors WHERE 1=1"
        values = []

        if search:
            query += " AND full_name LIKE %s"
            values.append(f"%{search}%")

        if blood_group:
            query += " AND blood_group = %s"
            values.append(blood_group)

        query += " ORDER BY donor_id DESC"

        cursor.execute(query, values)
        donors = cursor.fetchall()

        return render_template(
            'donor_list.html',
            donors=donors,
            search=search,
            selected_blood_group=blood_group
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# DONATION MANAGEMENT ROUTE
# ==========================================

@app.route('/donations', methods=['GET', 'POST'])
def donations():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    if request.method == 'POST':

        try:

            donor_id = request.form['donor_id']
            blood_group = request.form['blood_group']
            donation_date = request.form['donation_date']

            try:
                units = Decimal(request.form['units'])

                if not units.is_finite() or units <= 0:
                    raise ValueError()

            except (InvalidOperation, ValueError):
                flash("Donation units must be a valid positive number.")
                return redirect(url_for('donations'))

            cursor.execute("""
                SELECT blood_group
                FROM donors
                WHERE donor_id = %s
            """, (donor_id,))

            donor = cursor.fetchone()

            if not donor:
                flash("Selected donor does not exist.")
                return redirect(url_for('donations'))

            if donor['blood_group'] != blood_group:
                flash("Blood group does not match the donor's record.")
                return redirect(url_for('donations'))

            cursor.execute("""
                INSERT INTO donations
                (
                    donor_id,
                    blood_group,
                    units,
                    donation_date,
                    screening_status
                )
                VALUES (%s, %s, %s, %s, 'Pending')
            """, (
                donor_id,
                blood_group,
                units,
                donation_date
            ))

            connection.commit()

            flash("Donation recorded successfully! Status: Pending.")

        except Exception:
            connection.rollback()
            flash("Could not record donation. Please check the details.")

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for('donations'))

    try:

        cursor.execute("""
            SELECT donor_id, full_name, blood_group
            FROM donors
            ORDER BY full_name
        """)

        donors = cursor.fetchall()

        cursor.execute("""
            SELECT
                donations.donation_id,
                donors.full_name,
                donations.blood_group,
                donations.units,
                donations.donation_date,
                donations.screening_status
            FROM donations
            JOIN donors
            ON donations.donor_id = donors.donor_id
            ORDER BY donations.donation_date DESC
        """)

        donation_records = cursor.fetchall()

        return render_template(
            'donations.html',
            donors=donors,
            donation_records=donation_records
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# DONATION APPROVAL AND REJECTION
# ==========================================

@app.route('/donations/<int:donation_id>/update', methods=['POST'])
def update_donation(donation_id):

    new_status = request.form.get('screening_status')

    if new_status not in ['Approved', 'Rejected']:
        flash("Invalid donation status.")
        return redirect(url_for('donations'))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        connection.start_transaction()

        cursor.execute("""
            SELECT *
            FROM donations
            WHERE donation_id = %s
            FOR UPDATE
        """, (donation_id,))

        donation = cursor.fetchone()

        if not donation:
            raise Exception("Donation not found.")

        if donation['screening_status'] != 'Pending':
            raise Exception(
                "This donation has already been processed."
            )

        if new_status == 'Approved':

            cursor.execute("""
                SELECT available_units
                FROM blood_inventory
                WHERE blood_group = %s
                FOR UPDATE
            """, (donation['blood_group'],))

            inventory = cursor.fetchone()

            if not inventory:
                raise Exception(
                    "Blood group not found in inventory."
                )

            cursor.execute("""
                UPDATE blood_inventory
                SET available_units = available_units + %s
                WHERE blood_group = %s
            """, (
                donation['units'],
                donation['blood_group']
            ))

            if cursor.rowcount != 1:
                raise Exception("Inventory could not be updated.")

        cursor.execute("""
            UPDATE donations
            SET screening_status = %s
            WHERE donation_id = %s
        """, (
            new_status,
            donation_id
        ))

        connection.commit()

        if new_status == 'Approved':
            flash(
                "Donation approved successfully! "
                "Inventory has been updated."
            )
        else:
            flash("Donation rejected successfully.")

    except Exception as error:

        connection.rollback()
        flash(str(error))

    finally:
        cursor.close()
        connection.close()

    return redirect(url_for('donations'))


# ==========================================
# HOSPITAL MANAGEMENT ROUTE
# ==========================================

@app.route('/hospitals', methods=['GET', 'POST'])
def hospitals():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    if request.method == 'POST':

        hospital_name = request.form['hospital_name']
        email = request.form.get('email') or None
        phone = request.form['phone']
        address = request.form.get('address') or None
        city = request.form.get('city') or None

        try:

            cursor.execute("""
                INSERT INTO hospitals
                (
                    hospital_name, email, phone,
                    address, city
                )
                VALUES (%s, %s, %s, %s, %s)
            """, (
                hospital_name, email, phone, address, city
            ))

            connection.commit()
            flash("Hospital registered successfully!")

        except Exception:
            connection.rollback()
            flash("Could not register hospital. Please check the details.")

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for('hospitals'))

    try:

        search = request.args.get('search', '').strip()

        if search:
            cursor.execute("""
                SELECT * FROM hospitals
                WHERE hospital_name LIKE %s OR city LIKE %s
                ORDER BY hospital_id DESC
            """, (f"%{search}%", f"%{search}%"))
        else:
            cursor.execute("""
                SELECT * FROM hospitals
                ORDER BY hospital_id DESC
            """)

        hospital_records = cursor.fetchall()

        return render_template(
            'hospitals.html',
            hospital_records=hospital_records,
            search=search
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# BLOOD REQUESTS ROUTE
# ==========================================

@app.route('/blood-requests', methods=['GET', 'POST'])
def blood_requests():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    if request.method == 'POST':

        hospital_id = request.form['hospital_id']
        blood_group = request.form['blood_group']
        requested_units = request.form['requested_units']
        priority = request.form['priority']

        try:

            units = Decimal(requested_units)

            if not units.is_finite() or units <= 0:
                flash("Requested units must be greater than zero.")
                return redirect(url_for('blood_requests'))

            if priority not in ['Normal', 'High', 'Urgent']:
                flash("Invalid request priority.")
                return redirect(url_for('blood_requests'))

            cursor.execute("""
                INSERT INTO blood_requests
                (
                    hospital_id, blood_group,
                    requested_units, priority, request_status
                )
                VALUES (%s, %s, %s, %s, 'Pending')
            """, (
                hospital_id, blood_group, units, priority
            ))

            connection.commit()
            flash("Blood request submitted successfully!")

        except (InvalidOperation, ValueError):
            connection.rollback()
            flash("Requested units must be a valid positive number.")

        except Exception:
            connection.rollback()
            flash("Could not submit the request. Please check the details.")

        finally:
            cursor.close()
            connection.close()

        return redirect(url_for('blood_requests'))

    try:

        cursor.execute("""
            SELECT hospital_id, hospital_name
            FROM hospitals
            ORDER BY hospital_name
        """)

        hospitals = cursor.fetchall()

        cursor.execute("""
            SELECT
                blood_requests.request_id,
                hospitals.hospital_name,
                blood_requests.blood_group,
                blood_requests.requested_units,
                blood_requests.priority,
                blood_requests.request_status,
                blood_requests.request_date
            FROM blood_requests
            JOIN hospitals
            ON blood_requests.hospital_id = hospitals.hospital_id
            ORDER BY blood_requests.request_date DESC
        """)

        request_records = cursor.fetchall()

        return render_template(
            'blood_requests.html',
            hospitals=hospitals,
            request_records=request_records
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# BLOOD REQUEST APPROVAL & FULFILMENT
# ==========================================

@app.route('/blood-requests/<int:request_id>/update', methods=['POST'])
def update_blood_request(request_id):

    new_status = request.form.get('request_status')

    if new_status not in ['Approved', 'Rejected', 'Fulfilled']:
        flash("Invalid request status.")
        return redirect(url_for('blood_requests'))

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        connection.start_transaction()

        cursor.execute("""
            SELECT *
            FROM blood_requests
            WHERE request_id = %s
            FOR UPDATE
        """, (request_id,))

        blood_request = cursor.fetchone()

        if not blood_request:
            raise Exception("Request not found.")

        current_status = blood_request['request_status']

        if new_status in ['Approved', 'Rejected']:

            if current_status != 'Pending':
                raise Exception("Only pending requests can be updated.")

        elif new_status == 'Fulfilled':

            if current_status != 'Approved':
                raise Exception("Only approved requests can be fulfilled.")

            cursor.execute("""
                SELECT available_units
                FROM blood_inventory
                WHERE blood_group = %s
                FOR UPDATE
            """, (blood_request['blood_group'],))

            inventory = cursor.fetchone()

            if not inventory:
                raise Exception("Blood group not found in inventory.")

            requested_units = Decimal(str(blood_request['requested_units']))
            available_units = Decimal(str(inventory['available_units']))

            if available_units < requested_units:
                raise Exception("Insufficient inventory.")

            cursor.execute("""
                UPDATE blood_inventory
                SET available_units = available_units - %s
                WHERE blood_group = %s
            """, (
                requested_units,
                blood_request['blood_group']
            ))

        cursor.execute("""
            UPDATE blood_requests
            SET request_status = %s
            WHERE request_id = %s
        """, (new_status, request_id))

        connection.commit()
        flash("Blood request updated successfully!")

    except Exception as error:
        connection.rollback()
        flash(str(error))

    finally:
        cursor.close()
        connection.close()

    return redirect(url_for('blood_requests'))


# ==========================================
# REPORTS & ANALYTICS ROUTE
# ==========================================

@app.route('/reports')
def reports():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("SELECT COUNT(*) AS total FROM donors")
        total_donors = cursor.fetchone()['total']

        cursor.execute("SELECT COUNT(*) AS total FROM donations")
        total_donations = cursor.fetchone()['total']

        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM donations
            WHERE screening_status = 'Approved'
        """)
        approved_donations = cursor.fetchone()['total']

        cursor.execute("SELECT COUNT(*) AS total FROM hospitals")
        total_hospitals = cursor.fetchone()['total']

        cursor.execute("""
            SELECT request_status, COUNT(*) AS total
            FROM blood_requests
            GROUP BY request_status
        """)
        request_stats = cursor.fetchall()

        request_counts = {
            row['request_status']: row['total']
            for row in request_stats
        }

        cursor.execute("""
            SELECT
                blood_group,
                COUNT(*) AS donation_count,
                COALESCE(SUM(units), 0) AS total_units
            FROM donations
            WHERE screening_status = 'Approved'
            GROUP BY blood_group
            ORDER BY FIELD(
                blood_group,
                'A+', 'A-', 'B+', 'B-',
                'AB+', 'AB-', 'O+', 'O-'
            )
        """)
        donation_stats = cursor.fetchall()

        cursor.execute("""
            SELECT
                hospitals.hospital_name,
                COUNT(blood_requests.request_id) AS total_requests,
                COALESCE(SUM(blood_requests.requested_units), 0) AS total_units
            FROM hospitals
            LEFT JOIN blood_requests
            ON hospitals.hospital_id = blood_requests.hospital_id
            GROUP BY hospitals.hospital_id, hospitals.hospital_name
            ORDER BY total_units DESC
        """)
        hospital_stats = cursor.fetchall()

        return render_template(
            'reports.html',
            total_donors=total_donors,
            total_donations=total_donations,
            approved_donations=approved_donations,
            total_hospitals=total_hospitals,
            pending_requests=request_counts.get('Pending', 0),
            approved_requests=request_counts.get('Approved', 0),
            fulfilled_requests=request_counts.get('Fulfilled', 0),
            rejected_requests=request_counts.get('Rejected', 0),
            donation_stats=donation_stats,
            hospital_stats=hospital_stats
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# SETTINGS ROUTE
# ==========================================

@app.route('/settings')
def settings():

    return render_template(
        'settings.html',
        admin_username=session.get('admin_username', 'Administrator')
    )


# ==========================================
# CSV GENERATOR
# ==========================================

def generate_csv(filename, headers, rows):

    output = StringIO()
    writer = csv.writer(output)

    writer.writerow(headers)

    for row in rows:
        writer.writerow(row)

    response = Response(
        output.getvalue(),
        mimetype='text/csv; charset=utf-8'
    )

    response.headers['Content-Disposition'] = (
        f'attachment; filename="{filename}"'
    )

    return response


# ==========================================
# EXPORT DONATIONS
# ==========================================

@app.route('/reports/export/donations')
def export_donations():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT
                donation_id,
                donor_id,
                blood_group,
                units,
                donation_date,
                screening_status
            FROM donations
            ORDER BY donation_date DESC
        """)

        records = cursor.fetchall()

        rows = [
            [
                record['donation_id'],
                record['donor_id'],
                record['blood_group'],
                record['units'],
                record['donation_date'],
                record['screening_status']
            ]
            for record in records
        ]

        return generate_csv(
            'hemora_donations.csv',
            [
                'Donation ID',
                'Donor ID',
                'Blood Group',
                'Units',
                'Donation Date',
                'Screening Status'
            ],
            rows
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# EXPORT INVENTORY
# ==========================================

@app.route('/reports/export/inventory')
def export_inventory():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT blood_group, available_units
            FROM blood_inventory
            ORDER BY FIELD(
                blood_group,
                'A+', 'A-', 'B+', 'B-',
                'AB+', 'AB-', 'O+', 'O-'
            )
        """)

        records = cursor.fetchall()

        rows = [
            [record['blood_group'], record['available_units']]
            for record in records
        ]

        return generate_csv(
            'hemora_inventory.csv',
            ['Blood Group', 'Available Units'],
            rows
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# EXPORT HOSPITAL REQUESTS
# ==========================================

@app.route('/reports/export/requests')
def export_requests():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT
                hospitals.hospital_name,
                blood_requests.blood_group,
                blood_requests.requested_units,
                blood_requests.priority,
                blood_requests.request_status,
                blood_requests.request_date
            FROM blood_requests
            JOIN hospitals
            ON blood_requests.hospital_id = hospitals.hospital_id
            ORDER BY blood_requests.request_date DESC
        """)

        records = cursor.fetchall()

        rows = [
            [
                record['hospital_name'],
                record['blood_group'],
                record['requested_units'],
                record['priority'],
                record['request_status'],
                record['request_date']
            ]
            for record in records
        ]

        return generate_csv(
            'hemora_hospital_requests.csv',
            [
                'Hospital',
                'Blood Group',
                'Requested Units',
                'Priority',
                'Request Status',
                'Request Date'
            ],
            rows
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# INVENTORY ROUTE
# ==========================================

@app.route('/inventory')
def inventory():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT blood_group, available_units
            FROM blood_inventory
            ORDER BY FIELD(
                blood_group,
                'A+', 'A-', 'B+', 'B-',
                'AB+', 'AB-', 'O+', 'O-'
            )
        """)

        inventory_records = cursor.fetchall()

        total_units = sum(
            float(record['available_units'] or 0)
            for record in inventory_records
        )

        total_groups = len(inventory_records)

        return render_template(
            'inventory.html',
            inventory_records=inventory_records,
            total_units=total_units,
            total_groups=total_groups
        )

    finally:
        cursor.close()
        connection.close()


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == '__main__':
    app.run(debug=True, port=8000)