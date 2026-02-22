from flask import Flask, render_template, request, redirect, url_for, flash, session, Response, json
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from datetime import datetime, timedelta, timezone
from jinja2 import Undefined
import os, csv, io, random

# === EMAIL ALERT (NEW) ===
# Added imports for sending emails and running a background checker
import smtplib, threading, time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# -------------------- CONFIG --------------------
app = Flask(__name__)
app.config['SECRET_KEY'] = 'warehousepro-key'
basedir = os.path.abspath(os.path.dirname(__file__))
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'site.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# === EMAIL ALERT CONFIG (NEW) ===
# Replace SENDER_PASSWORD with your 16-char Gmail app password (no spaces)
SENDER_EMAIL = os.environ.get("SENDER_EMAIL")
SENDER_PASSWORD = os.environ.get("EMAIL_PASSWORD")
RECEIVER_EMAIL = os.environ.get("RECEIVER_EMAIL")

# -------------------- MODELS --------------------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='Staff')

    def set_password(self, raw_password):
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password_hash, raw_password)


class Medicine(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(220), nullable=False)
    category = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    manufacturer = db.Column(db.String(120))
    quantity = db.Column(db.Integer, nullable=False, default=0)
    price = db.Column(db.Float, nullable=False, default=0.0)
    expiry_date = db.Column(db.Date, nullable=False)
    reorder_level = db.Column(db.Integer, default=10)
    barcode = db.Column(db.String(40), unique=True, nullable=True)


class Sale(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicine.id'), nullable=False)
    quantity_sold = db.Column(db.Integer, nullable=False)
    total_price = db.Column(db.Float, nullable=False)
    sold_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    sold_by = db.Column(db.Integer, db.ForeignKey('user.id'))

    medicine = db.relationship('Medicine', backref='sales')
    user = db.relationship('User', backref='sales')

# -------------------- HELPERS --------------------
def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if session.get('role') != 'Admin':
            flash('Access denied. Admins only.', 'danger')
            return redirect(url_for('staff_dashboard'))
        return f(*args, **kwargs)
    return wrapper

# === EMAIL ALERT FUNCTIONS (NEW) ===
def send_low_stock_email(low_stock_items):
    """
    Sends an HTML email listing low stock medicines.
    """
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = "⚠️ WarehousePro Low Stock Alert"
        msg["From"] = SENDER_EMAIL
        msg["To"] = RECEIVER_EMAIL

        body = "<h3>The following medicines are below reorder level:</h3><ul>"
        for med in low_stock_items:
            body += f"<li><b>{med.name}</b> — Quantity: {med.quantity}, Reorder Level: {med.reorder_level}</li>"
        body += "</ul><p>Please restock to maintain availability.</p>"

        msg.attach(MIMEText(body, "html"))

        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.sendmail(SENDER_EMAIL, RECEIVER_EMAIL, msg.as_string())

        print("✅ Low stock email sent successfully.")
    except Exception as e:
        # Print the exception to console for debugging (don't crash app)
        print("❌ Error sending low stock email:", e)

def low_stock_checker():
    """
    Background loop that checks low-stock medicines every 12 hours and sends an email.
    Runs inside app context.
    """
    with app.app_context():
        while True:
            try:
                low_stock_items = Medicine.query.filter(Medicine.quantity < Medicine.reorder_level).all()
                if low_stock_items:
                    send_low_stock_email(low_stock_items)
                else:
                    print("✅ No low-stock items at this time.")
            except Exception as e:
                print("❌ Error in low_stock_checker loop:", e)
            # Sleep for 12 hours
            time.sleep(12 * 60 * 60)

# -------------------- ROUTES --------------------
@app.route('/', endpoint='home')
@login_required
def home():
    if session.get('role') == 'Admin':
        return redirect(url_for('admin_dashboard'))
    return redirect(url_for('staff_dashboard'))

# ---- Authentication ----
@app.route('/register', methods=['GET', 'POST'], endpoint='register')
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email = request.form['email'].strip().lower()
        password = request.form['password']
        role = request.form['role']

        if role == 'Admin':
            passcode = request.form.get('passcode', '')
            if passcode != 'admin1236':
                flash('Invalid admin passcode.', 'danger')
                return redirect(url_for('register'))

        if User.query.filter((User.username == username) | (User.email == email)).first():
            flash('Username or Email already exists!', 'danger')
            return redirect(url_for('register'))

        user = User(username=username, email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash('Registration successful! You can now login.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'], endpoint='login')
def login():
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        user = User.query.filter_by(email=email).first()

        if user and user.check_password(password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['role'] = user.role
            flash(f"Welcome, {user.username}!", "success")
            return redirect(url_for('home'))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')

@app.route('/logout', endpoint='logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('login'))

# ---- Manage Products ----
@app.route('/manage_products', endpoint='manage_products')
@login_required
@admin_required
def manage_products():
    medicines = Medicine.query.order_by(Medicine.category, Medicine.name).all()
    grouped = {}
    for m in medicines:
        grouped.setdefault(m.category, []).append(m)
    return render_template('manage_products.html', grouped=grouped)

@app.route('/manage_products/update/<int:med_id>', methods=['POST'], endpoint='update_medicine')
@login_required
@admin_required
def update_medicine(med_id):
    med = Medicine.query.get_or_404(med_id)
    try:
        med.name = request.form['name'].strip()
        med.category = request.form['category'].strip()
        med.description = request.form.get('description', '').strip()
        med.manufacturer = request.form.get('manufacturer', '').strip()
        med.quantity = int(request.form.get('quantity') or 0)
        med.price = float(request.form.get('price') or 0.0)
        med.expiry_date = datetime.strptime(request.form.get('expiry_date'), '%Y-%m-%d').date()
        med.reorder_level = int(request.form.get('reorder_level') or 10)
        med.barcode = request.form.get('barcode') or med.barcode
        db.session.commit()
        flash(f"{med.name} updated successfully!", 'success')
    except Exception as e:
        db.session.rollback()
        flash(f"Error updating medicine: {e}", 'danger')
    return redirect(url_for('manage_products'))

@app.route('/manage_products/delete/<int:med_id>', methods=['POST'], endpoint='delete_medicine')
@login_required
@admin_required
def delete_medicine(med_id):
    med = Medicine.query.get_or_404(med_id)
    db.session.delete(med)
    db.session.commit()
    flash(f"{med.name} deleted successfully.", "info")
    return redirect(url_for('manage_products'))

# ---- Sell Products ----
@app.route('/sell_products', methods=['GET', 'POST'], endpoint='sell_products')
@login_required
def sell_products():
    """
    Now accepts an optional GET param 'medicine_id' to pre-select a medicine on the sell page.
    POST behavior is unchanged.
    """
    medicines = Medicine.query.order_by(Medicine.name).all()

    # Accept medicine_id from GET (pre-selection)
    selected_med_id = request.args.get('medicine_id', default=None, type=int)

    if request.method == 'POST':
        med_id = int(request.form['medicine_id'])
        qty = int(request.form['quantity'])
        med = Medicine.query.get_or_404(med_id)

        if med.quantity < qty:
            flash('Not enough stock available.', 'danger')
            return redirect(url_for('sell_products'))

        med.quantity -= qty
        total_price = round(med.price * qty, 2)
        sale = Sale(medicine_id=med.id, quantity_sold=qty, total_price=total_price, sold_by=session['user_id'])
        db.session.add(sale)
        db.session.commit()
        flash(f"Sale successful! {qty} units of {med.name} sold.", "success")
        return render_template('receipt.html', sale=sale)

    return render_template('sell_medicine.html', medicines=medicines, selected_med_id=selected_med_id)

# ---- Reports ----
@app.route('/reports', endpoint='reports')
@login_required
@admin_required
def reports():
    from sqlalchemy import and_
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    query = Sale.query.join(Medicine).join(User).order_by(Sale.sold_at.desc())

    if start_date and end_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
            end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
            query = query.filter(Sale.sold_at >= start, Sale.sold_at < end)
        except ValueError:
            flash("Invalid date format.", "danger")

    sales = query.all()
    total_sales = sum(s.total_price for s in sales)
    total_transactions = len(sales)

    return render_template(
        "reports.html",
        sales=sales,
        total_sales=total_sales,
        total_transactions=total_transactions,
        start_date=start_date,
        end_date=end_date
    )

# ---- Predictive Insights ----
@app.route('/predictive_insights', endpoint='predictive_insights')
@login_required
@admin_required
def predictive_insights():
    from sqlalchemy import extract, func

    # --- Seasonal forecast (kept same) ---
    seasonal_forecast = {
        "Summer": {"high": ["ORS Sachets", "Sunscreen Lotion", "Glucose D", "Paracetamol"],
                   "low": ["Cough Syrup", "Cold Tablets", "Vapor Rub"]},
        "Monsoon": {"high": ["Paracetamol", "Cough Syrup", "Antibiotics", "Pain Relief Balm"],
                    "low": ["Sunscreen Lotion", "Vitamin D Tablets"]},
        "Winter": {"high": ["Cough Syrup", "Vapor Rub", "Cold Tablets", "Immunity Boosters"],
                   "low": ["ORS Sachets", "Sunscreen Lotion", "Glucose D"]},
        "Autumn": {"high": ["Multivitamins", "Paracetamol", "Cough Syrup"],
                   "low": ["Sunscreen Lotion", "ORS Sachets"]}
    }

    # --- Monthly Sales Summary (existing + include qty) ---
    monthly_data = (
        db.session.query(
            extract('year', Sale.sold_at).label('year'),
            extract('month', Sale.sold_at).label('month'),
            func.sum(Sale.total_price).label('total_sales'),
            func.sum(Sale.quantity_sold * Medicine.price).label('total_expenditure'),
            func.sum(Sale.quantity_sold).label('total_qty')
        )
        .join(Medicine)
        .group_by('year', 'month')
        .order_by(db.desc('year'), db.desc('month'))
        .all()
    )

    monthly_summary = []
    for row in monthly_data:
        try:
            month_name = datetime(int(row.year), int(row.month), 1).strftime('%B %Y')
        except Exception:
            month_name = f"{int(row.month):02d} {int(row.year)}"
        monthly_summary.append({
            'month': month_name,
            'year': int(row.year),
            'month_num': int(row.month),
            'total_sales': round(row.total_sales or 0, 2),
            'total_expenditure': round(row.total_expenditure or 0, 2),
            'total_qty': int(row.total_qty or 0)
        })

    # --- Top Medicines by Month (include current stock) (existing logic) ---
    top_meds_by_month = {}
    top_rows = (
        db.session.query(
            extract('year', Sale.sold_at).label('year'),
            extract('month', Sale.sold_at).label('month'),
            Medicine.id.label('med_id'),
            Medicine.name.label('name'),
            Medicine.quantity.label('stock'),
            func.sum(Sale.quantity_sold).label('qty')
        )
        .join(Medicine)
        .group_by('year', 'month', Medicine.id, Medicine.name, Medicine.quantity)
        .order_by(db.desc('year'), db.desc('month'))
        .all()
    )
    for row in top_rows:
        month_name = datetime(int(row.year), int(row.month), 1).strftime('%B %Y')
        if month_name not in top_meds_by_month:
            top_meds_by_month[month_name] = []
        top_meds_by_month[month_name].append({
            'name': row.name,
            'qty': int(row.qty),
            'stock': int(row.stock) if row.stock is not None else None
        })

    for month, meds in top_meds_by_month.items():
        meds.sort(key=lambda x: x['qty'], reverse=True)

    top_meds_by_month = dict(
        sorted(top_meds_by_month.items(), key=lambda x: datetime.strptime(x[0], "%B %Y"), reverse=True)
    )

    # --- Next Month Prediction (existing basic logic) ---
    next_month_pred = None
    if monthly_summary:
        sales_values = [m['total_sales'] for m in monthly_summary[:3]] if len(monthly_summary) >= 1 else []
        if len(sales_values) >= 1:
            avg_sales = sum(sales_values) / len(sales_values)
            next_month_pred = round(avg_sales * 1.05, 2)

    # --- Coming Month Season Calculation (existing) ---
    current_date = datetime.now()
    next_month_num = 1 if current_date.month == 12 else current_date.month + 1
    next_month_name = datetime(current_date.year, next_month_num, 1).strftime("%B %Y")

    if next_month_num in [12, 1, 2]:
        current_season = "Winter"
    elif next_month_num in [3, 4, 5]:
        current_season = "Summer"
    elif next_month_num in [6, 7, 8, 9]:
        current_season = "Monsoon"
    else:
        current_season = "Autumn"

    growth_factors = {"Winter": 1.12, "Summer": 1.05, "Monsoon": 1.08, "Autumn": 1.04}
    predicted_next_sales = None
    if next_month_pred:
        predicted_next_sales = round(next_month_pred * growth_factors[current_season], 2)

    # === NEW: Predict for every month of next year (12 months) ===
    # Baseline selection:
    try:
        # Baseline: average of last 3 months in monthly_summary (most recent months),
        # else overall average from DB monthly data, else fallback to a small constant.
        if len(monthly_summary) >= 3:
            baseline = sum([m['total_sales'] for m in monthly_summary[:3]]) / 3.0
        elif len(monthly_summary) >= 1:
            baseline = sum([m['total_sales'] for m in monthly_summary]) / len(monthly_summary)
        else:
            # compute overall avg directly from DB as fallback
            agg = db.session.query(func.coalesce(func.avg(func.coalesce(func.sum(Sale.total_price), 0)), 0)).all()
            baseline = 10000.0 if not agg else (monthly_summary[0]['total_sales'] if monthly_summary else 10000.0)
    except Exception:
        baseline = 10000.0

    # Compute historical averages required to estimate profit margin and avg unit price
    try:
        total_sales_all = sum(m['total_sales'] for m in monthly_summary) or 0.0
        total_expend_all = sum(m['total_expenditure'] for m in monthly_summary) or 0.0
        total_qty_all = sum(m['total_qty'] for m in monthly_summary) or 0
        if total_sales_all > 0:
            avg_margin = max(0.0, (total_sales_all - total_expend_all) / total_sales_all)
            avg_price_per_unit = (total_sales_all / total_qty_all) if total_qty_all > 0 else None
        else:
            avg_margin = 0.25  # default 25% margin
            avg_price_per_unit = None
    except Exception:
        avg_margin = 0.25
        avg_price_per_unit = None

    # Build predictions list for next year
    monthly_predictions = []
    next_year = current_date.year + 1
    for m in range(1, 13):
        # month label
        try:
            month_label = datetime(next_year, m, 1).strftime("%B %Y")
        except Exception:
            month_label = f"{m:02d} {next_year}"

        # season for that month
        if m in [12, 1, 2]:
            season = "Winter"
        elif m in [3, 4, 5]:
            season = "Summer"
        elif m in [6, 7, 8, 9]:
            season = "Monsoon"
        else:
            season = "Autumn"

        season_factor = growth_factors.get(season, 1.0)

        # small monthly trend (so months vary slightly across year)
        # center around 0, scale small
        monthly_trend = 1.0 + ((m - 6) * 0.006)  # ± ~0.036 across the year

        predicted_sales_value = round(baseline * season_factor * monthly_trend, 2)

        # predicted profit using historical average margin (fallback to 25%)
        predicted_profit_value = round(predicted_sales_value * (avg_margin if avg_margin >= 0 else 0.25), 2)

        # predicted quantity: if we have average price per unit from history, use it
        if avg_price_per_unit and avg_price_per_unit > 0:
            predicted_qty_value = max(1, int(round(predicted_sales_value / avg_price_per_unit)))
        else:
            # fallback: estimate qty from historical avg qty scaled by ratio of this predicted sales to historical avg sales
            avg_monthly_qty = (total_qty_all / len(monthly_summary)) if monthly_summary and total_qty_all > 0 else None
            avg_monthly_sales = (total_sales_all / len(monthly_summary)) if monthly_summary and total_sales_all > 0 else None
            if avg_monthly_qty and avg_monthly_sales and avg_monthly_sales > 0:
                predicted_qty_value = max(1, int(round(avg_monthly_qty * (predicted_sales_value / avg_monthly_sales))))
            else:
                # final fallback: use a nominal units number
                predicted_qty_value = max(1, int(round(predicted_sales_value / 50.0)))  # assume avg ₹50 per unit if nothing else

        monthly_predictions.append({
            'month': month_label,
            'month_num': m,
            'year': next_year,
            'predicted_sales': round(predicted_sales_value, 2),
            'predicted_profit': round(predicted_profit_value, 2),
            'predicted_qty': int(predicted_qty_value),
            'season': season
        })

    # months for dropdown (labels)
    months_next_year = [datetime(next_year, m, 1).strftime("%B %Y") for m in range(1, 13)]

    forecast_path = os.path.join('static', 'weather_behavior_forecast.png')

    return render_template(
        'predictive_insights.html',
        forecast_image=forecast_path,
        seasonal_forecast=seasonal_forecast,
        monthly_summary=monthly_summary,
        top_meds_by_month=top_meds_by_month,
        next_month_pred=next_month_pred,
        predicted_next_sales=predicted_next_sales,
        next_month_name=next_month_name,
        current_season=current_season,
        datetime_now=current_date,
        # NEW:
        monthly_predictions=monthly_predictions,
        months_next_year=months_next_year
    )

# ---- Regenerate Forecast ----
@app.route('/regenerate_forecast', endpoint='regenerate_forecast')
@login_required
@admin_required
def regenerate_forecast():
    flash("🔄 AI Forecast refreshed successfully!", "success")
    return redirect(url_for('predictive_insights'))

# ---- Generate Jan–Sep 2025 ----
@app.route('/generate_jan_to_sep_sales')
@login_required
@admin_required
def generate_jan_to_sep_sales():
    from sqlalchemy import extract
    medicines = Medicine.query.all()
    if not medicines:
        flash("⚠️ No medicines found! Please add medicines first.", "warning")
        return redirect(url_for('manage_products'))
    october_sales = Sale.query.filter(
        extract('month', Sale.sold_at) == 10,
        extract('year', Sale.sold_at) == 2025
    ).all()
    if not october_sales:
        flash("⚠️ No October 2025 data found to base generation on!", "warning")
        return redirect(url_for('predictive_insights'))
    existing_sales = Sale.query.filter(
        extract('year', Sale.sold_at) == 2025,
        extract('month', Sale.sold_at) < 10
    ).all()
    for s in existing_sales:
        db.session.delete(s)
    db.session.commit()

    months_desc = [9, 8, 7, 6, 5, 4, 3, 2, 1]
    seasonal_focus = {
        "winter": ["cold", "flu", "fever", "cough", "dolo", "crocin", "nimucet", "vapor", "phenylephrine"],
        "summer": ["pain", "aspirin", "brufen", "multivitamin", "syrup", "saline", "ors", "glucose"],
        "monsoon": ["cold", "flu", "fever", "antibiotic", "cetirizine", "naproxen", "combiflam", "paracetamol"]
    }
    season_factors = {"winter": (1.1, 1.35), "summer": (0.8, 1.0), "monsoon": (1.0, 1.2)}
    created_records = 0
    for month in months_desc:
        if month in [1, 2]:
            season = "winter"
        elif month in [3, 4, 5, 6]:
            season = "summer"
        else:
            season = "monsoon"
        min_factor, max_factor = season_factors[season]
        focus_words = seasonal_focus[season]
        season_meds = [m for m in medicines if any(word in (m.name or "").lower() for word in focus_words)]
        other_meds = random.sample(medicines, min(3, len(medicines))) if len(medicines) > 3 else medicines
        month_meds = list(set(season_meds + other_meds))
        if season == "summer":
            month_meds = random.sample(month_meds, max(5, int(len(month_meds) * 0.8)))
        for med in month_meds:
            base_sale = random.choice(october_sales)
            base_price = base_sale.total_price
            base_qty = base_sale.quantity_sold
            name_lower = med.name.lower()
            if any(word in name_lower for word in focus_words):
                factor = random.uniform(max_factor - 0.05, max_factor)
            else:
                factor = random.uniform(min_factor, (min_factor + max_factor) / 2)
            trend = 1 + ((month - 5) * 0.015)
            adjusted_factor = factor * trend
            qty = max(1, int(base_qty * adjusted_factor))
            price = round(base_price * adjusted_factor, 2)
            new_sale = Sale(
                medicine_id=med.id,
                quantity_sold=qty,
                total_price=price,
                sold_at=datetime(2025, month, random.randint(1, 28)),
                sold_by=base_sale.sold_by
            )
            db.session.add(new_sale)
            created_records += 1
    db.session.commit()
    flash(f"✅ Successfully generated {created_records} season-based AI sales for Jan–Sep 2025!", "success")
    return redirect(url_for('predictive_insights'))

# ---- Dashboards ----
@app.route('/admin_dashboard', endpoint='admin_dashboard')
@login_required
@admin_required
def admin_dashboard():
    total_medicines = Medicine.query.count()
    total_sales_value = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price), 0)).scalar()
    low_stock = Medicine.query.filter(Medicine.quantity < Medicine.reorder_level).all()
    top_meds = (
        db.session.query(Medicine.name, db.func.coalesce(db.func.sum(Sale.quantity_sold), 0).label("qty"))
        .outerjoin(Sale, Medicine.id == Sale.medicine_id)
        .group_by(Medicine.id)
        .order_by(db.text("qty DESC"))
        .limit(10)
        .all()
    )
    med_labels = [m[0] for m in top_meds]
    med_values = [int(m[1]) for m in top_meds]
    season_labels = ["Summer", "Monsoon", "Autumn", "Winter"]
    season_values = [12000, 15000, 10000, 18000]
    return render_template(
        "admin_dashboard.html",
        total_medicines=total_medicines,
        total_sales=round(float(total_sales_value), 2),
        low_stock=low_stock,
        med_labels=med_labels,
        med_values=med_values,
        season_labels=season_labels,
        season_values=season_values
    )

@app.route('/staff_dashboard', endpoint='staff_dashboard')
@login_required
def staff_dashboard():
    total_medicines = Medicine.query.count()
    total_sales_value = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price), 0)).scalar()
    low_stock = Medicine.query.filter(Medicine.quantity < Medicine.reorder_level).all()

    # === TOP SELLING MEDICINES (GRAPH FIX) ===
    top_meds = (
        db.session.query(
            Medicine.name,
            db.func.coalesce(db.func.sum(Sale.quantity_sold), 0).label("qty")
        )
        .outerjoin(Sale, Medicine.id == Sale.medicine_id)
        .group_by(Medicine.id)
        .order_by(db.text("qty DESC"))
        .limit(10)
        .all()
    )

    med_labels = [m[0] for m in top_meds]
    med_values = [int(m[1]) for m in top_meds]

    return render_template(
        "staff_dashboard.html",
        total_medicines=total_medicines,
        total_sales=round(float(total_sales_value), 2),
        low_stock=low_stock,
        med_labels=med_labels,     # <-- added
        med_values=med_values      # <-- added
    )


# ✅ FIX ONLY THIS (added scan route)
@app.route('/scan', methods=['GET', 'POST'], endpoint='scan')
@login_required
def scan():
    barcode = None
    medicine = None
    if request.method == 'POST':
        barcode = request.form.get('barcode', '').strip()
        if barcode:
            medicine = Medicine.query.filter_by(barcode=barcode).first()
            if not medicine:
                flash('No medicine found with that barcode.', 'warning')
    return render_template('scan.html', barcode=barcode, medicine=medicine)

# ---- About ----
@app.route('/about', endpoint='about')
def about():
    return render_template('about.html')

# ---- Safe JSON ----
@app.template_filter('safejson')
def safejson(value):
    try:
        if value is None or isinstance(value, Undefined):
            return '[]'
        return json.dumps(value)
    except Exception:
        return '[]'

# ---- DB Setup ----
def create_admin_if_missing():
    if not User.query.filter_by(email='admin@demo.com').first():
        admin = User(username='Admin', email='admin@demo.com', role='Admin')
        admin.set_password('admin1236')
        db.session.add(admin)
        db.session.commit()

# ---- EXPORT REPORTS CSV ----
@app.route('/export_reports_csv')
@login_required
@admin_required
def export_reports_csv():
    from io import StringIO
    import csv
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    query = Sale.query.join(Medicine).join(User).order_by(Sale.sold_at.desc())
    if start_date and end_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
            end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
            query = query.filter(Sale.sold_at >= start, Sale.sold_at < end)
        except ValueError:
            flash("Invalid date format.", "danger")
    sales = query.all()
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["#", "Medicine", "Quantity Sold", "Total Price (₹)", "Sold At", "Sold By"])
    for i, s in enumerate(sales, start=1):
        writer.writerow([
            i,
            s.medicine.name if s.medicine else "-",
            s.quantity_sold,
            f"{s.total_price:.2f}",
            s.sold_at.strftime("%Y-%m-%d %H:%M") if s.sold_at else "-",
            s.user.username if s.user else "—"
        ])
    response = Response(output.getvalue(), mimetype="text/csv")
    filename = "sales_reports_filtered.csv" if start_date and end_date else "sales_reports_all.csv"
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response

# -------------------- ALTERNATIVES PAGE (NEW) --------------------
ALTERNATIVES_JSON_PATH = os.path.join(basedir, "alternatives.json")

def load_alternatives_map():
    """
    Loads a mapping from canonical medicine name (lowercased) -> list of alternative names.
    If the file is missing or invalid, returns an empty dict.
    """
    try:
        if os.path.exists(ALTERNATIVES_JSON_PATH):
            with open(ALTERNATIVES_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Normalize keys to lowercase for flexible matching
                return {k.strip().lower(): [a.strip() for a in v] for k, v in data.items() if isinstance(v, list)}
    except Exception as e:
        print("⚠️ Error loading alternatives.json:", e)
    return {}

def find_medicine_by_name(name):
    """Return Medicine object by exact name (case-insensitive) or None."""
    if not name:
        return None
    return Medicine.query.filter(db.func.lower(Medicine.name) == name.strip().lower()).first()

def get_top_selling_medicine_for_category(category):
    """
    Find the top-selling medicine in a category by total quantity_sold.
    If there are no sales, fallback to the medicine with highest stock in that category.
    Returns Medicine or None.
    """
    # Try top by sales
    top = (
        db.session.query(Medicine, db.func.coalesce(db.func.sum(Sale.quantity_sold), 0).label("qty"))
        .outerjoin(Sale, Medicine.id == Sale.medicine_id)
        .filter(Medicine.category == category)
        .group_by(Medicine.id)
        .order_by(db.text("qty DESC"))
        .first()
    )
    if top:
        return top[0]  # Medicine object
    # Fallback: highest quantity in stock
    return Medicine.query.filter_by(category=category).order_by(Medicine.quantity.desc()).first()

@app.route('/alternatives', endpoint='alternatives')
@login_required
def alternatives():
    """
    Alternatives overview page:
      - For each category present in DB, find top-selling product
      - For each top product, attempt to load 2-3 alternatives from alternatives.json
      - If JSON mapping missing or insufficient, pick other medicines from same category
    """
    alt_map = load_alternatives_map()
    categories = [row[0] for row in db.session.query(Medicine.category).distinct().order_by(Medicine.category).all()]

    results = []  # list of dicts: { category, top_med, alternatives: [ {name, id, qty, price} ] }

    for cat in categories:
        top_med = get_top_selling_medicine_for_category(cat)
        alt_list = []

        # 1) Prefer explicit mapping from alternatives.json
        if top_med:
            key = (top_med.name or "").strip().lower()
            mapped = alt_map.get(key, [])
            for alt_name in mapped:
                # Prefer to return the actual Medicine object if exists in DB (same name)
                m = find_medicine_by_name(alt_name)
                if m and m.id != top_med.id:
                    alt_list.append(m)

        # 2) If mapping did not yield enough alternatives, use other top-selling meds in same category
        if len(alt_list) < 3:
            # Query other medicines in same category ordered by total sold then stock
            others = (
                db.session.query(Medicine, db.func.coalesce(db.func.sum(Sale.quantity_sold), 0).label("qty"))
                .outerjoin(Sale, Medicine.id == Sale.medicine_id)
                .filter(Medicine.category == cat, Medicine.id != (top_med.id if top_med else 0))
                .group_by(Medicine.id)
                .order_by(db.text("qty DESC"), Medicine.quantity.desc())
                .limit(6)
                .all()
            )
            for mrow in others:
                mobj = mrow[0]
                if len(alt_list) >= 3:
                    break
                # avoid duplicates
                if mobj not in alt_list:
                    alt_list.append(mobj)

        # 3) If still empty, try any other medicine in DB (last resort)
        if len(alt_list) == 0:
            fallback = Medicine.query.filter(Medicine.id != (top_med.id if top_med else 0)).limit(3).all()
            alt_list = fallback

        # Convert alternatives to simple dicts for template
        alt_dicts = []
        for a in alt_list[:3]:
            if a is None:
                continue
            alt_dicts.append({
                "id": a.id,
                "name": a.name,
                "quantity": a.quantity,
                "price": round(float(a.price or 0.0), 2),
                "manufacturer": a.manufacturer or ""
            })

        results.append({
            "category": cat,
            "top_med": {
                "id": top_med.id,
                "name": top_med.name,
                "quantity": top_med.quantity,
                "price": round(float(top_med.price or 0.0), 2),
                "manufacturer": top_med.manufacturer or ""
            } if top_med else None,
            "alternatives": alt_dicts
        })

    return render_template("alternatives.html", results=results)

with app.app_context():
    db.create_all()
    create_admin_if_missing()

# === START BACKGROUND EMAIL CHECKER THREAD ===
# Start the low-stock checker as a daemon thread so it doesn't block the main process.
# This is intentionally run after DB initialization so queries work immediately.
threading.Thread(target=low_stock_checker, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
    