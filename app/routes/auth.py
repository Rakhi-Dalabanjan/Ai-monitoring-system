from flask import Blueprint, render_template, redirect, url_for, flash, request, session, current_app
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import login_user, logout_user, login_required
from flask_mail import Message
from threading import Thread
import random

from ..models import User, set_otp, get_otp, ContactQuery
from .. import db
from app.extensions import mail

bp = Blueprint('auth', __name__)

# Registration
@bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']

        existing = User.query.filter_by(email=email).first()
        if existing:
            flash('❌ Email already exists.', 'register_error')
            return redirect(url_for('auth.register'))

        new_user = User(
            username=username,
            email=email,
            password=generate_password_hash(password),
            is_admin=False
        )
        db.session.add(new_user)
        db.session.commit()
        flash('✅ User registered successfully.', 'register_success')
        return redirect(url_for('auth.login'))

    return render_template('landing.html', show_register=True)

# Login
@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        user = User.query.filter_by(email=email).first()

        if not user:
            flash("❌ Email not found. Please register or try again.", "login_error")
            return redirect(url_for('auth.login'))

        if not check_password_hash(user.password, password):
            flash("❌ Incorrect password. Please try again.", "login_error")
            return redirect(url_for('auth.login'))

        login_user(user)
        return redirect(url_for('dashboard.admin_dashboard' if user.is_admin else 'dashboard.client_dashboard'))

    return render_template('landing.html', show_login=True)

# Asynchronous email sending
def send_async_email(app, msg):
    with app.app_context():
        mail.send(msg)

# Request OTP
@bp.route('/request-otp', methods=['GET', 'POST'])
def request_otp():
    if request.method == 'POST':
        email = request.form['email']
        user = User.query.filter_by(email=email).first()

        if not email:
            flash("❌ Please enter your email.", "otp_error")
            return redirect(url_for('auth.request_otp'))

        if not user:
            flash("❌ Email not found.", "otp_error")
            return redirect(url_for('auth.request_otp'))

        otp = str(random.randint(100000, 999999))
        set_otp(email, otp)

        msg = Message(
            subject="🔐 Your OTP Code",
            sender="your-email@gmail.com",
            recipients=[email],
            body=f"Your OTP code is: {otp}. It expires in 5 minutes."
        )
        Thread(target=send_async_email, args=(current_app._get_current_object(), msg)).start()
        session['reset_email'] = email

        flash("OTP sent! Please check your email.", "otp_verify_error")
        return redirect(url_for('auth.request_otp'))

    return render_template('landing.html')

# Verify OTP
@bp.route('/verify-otp', methods=['GET', 'POST'])
def verify_otp():
    email = session.get('reset_email')
    if not email:
        flash("⛔ Session expired. Please request OTP again.", "otp_error")
        return redirect(url_for('auth.request_otp'))

    user = User.query.filter_by(email=email).first()

    if request.method == 'POST':
        otp = request.form['otp']
        stored_otp = get_otp(email)

        if not user or stored_otp != otp:
            flash("❌ Incorrect or expired OTP.", "otp_verify_error")
            return redirect(url_for('auth.verify_otp'))

        session['otp_verified'] = True
        flash("OTP verified!", "password_reset_error")
        return redirect(url_for('auth.verify_otp'))

    return render_template('landing.html')

# Set New Password
@bp.route('/set-new-password', methods=['GET', 'POST'])
def set_new_password():
    email = session.get('reset_email')
    otp_verified = session.get('otp_verified')

    if not email or not otp_verified:
        flash("⛔ Please verify OTP first.", "otp_error")
        return redirect(url_for('auth.request_otp'))

    user = User.query.filter_by(email=email).first()

    if request.method == 'POST':
        new_password = request.form['new_password']
        confirm_password = request.form['confirm_password']

        if new_password != confirm_password:
            flash("❌ Passwords do not match.", "password_reset_error")
            return redirect(url_for('auth.set_new_password'))

        user.password = generate_password_hash(new_password)
        db.session.commit()

        session.pop('reset_email', None)
        session.pop('otp_verified', None)
        flash("✅ Password updated successfully!", "success")
        return redirect(url_for('auth.login'))

    return render_template('landing.html')

# Logout
@bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash("✅ Logged out.", 'logout_success')
    return redirect(url_for('auth.login'))

@bp.route('/contact', methods=['POST'])
def contact():
    name = request.form['name']
    phone = request.form['phone']
    email = request.form['email']
    message = request.form['message']
    query = ContactQuery(name=name, phone=phone, email=email, message=message)
    db.session.add(query)
    db.session.commit()
    flash('Thank you for contacting us!', 'success')
    return redirect('/')
