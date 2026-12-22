# -*- coding: utf-8 -*-
import streamlit as st
import pandas as pd
import mysql.connector
from mysql.connector import Error as mysql_error
from sqlalchemy import create_engine
import io
import sys  
from datetime import datetime
import os
import shutil
import warnings
import subprocess
import bcrypt
from PIL import Image
import base64
import time
import atexit
# مكتبات الـ PDF
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.units import cm
from reportlab.lib.enums import TA_RIGHT, TA_LEFT, TA_CENTER
import zipfile
import platform
import fitz
from sqlalchemy import text
from sqlalchemy.engine import URL
from functools import partial

# إخفاء تحذيرات Pandas 
warnings.filterwarnings("ignore", category=UserWarning)
# ================== الإعدادات وقاعدة البيانات السحابية الآمنة ==================
MYSQL_HOST = st.secrets["MYSQL_HOST"]
MYSQL_USER = st.secrets["MYSQL_USER"]
MYSQL_PASS = st.secrets["MYSQL_PASS"]
MYSQL_DB   = st.secrets["MYSQL_DB"]
MYSQL_PORT = int(st.secrets["MYSQL_PORT"])
ADMIN_PIN  = st.secrets["ADMIN_PIN"]

# إنشاء المجلدات الضرورية
for folder in ["assets", "invoice", "report", "backups", "uploads"]:
    os.makedirs(folder, exist_ok=True)

# إعدادات الاتصال المتوافقة مع TiDB Cloud (تتطلب SSL/TLS)
connect_args = {
    "ssl_disabled": False,
    "connection_timeout": 30
}

# بناء الرابط بأمان لتجنب أي مشاكل في الرموز الخاصة أو النقاط في اسم المستخدم
db_url = URL.create(
    drivername="mysql+mysqlconnector",
    username=MYSQL_USER,
    password=MYSQL_PASS,
    host=MYSQL_HOST,
    port=MYSQL_PORT,
    database=MYSQL_DB
)

# محرك SQLAlchemy المطور والمستقر للـ Cloud

engine = create_engine(
    db_url,
    connect_args=connect_args,
    pool_size=5, 
    max_overflow=10, 
    pool_recycle=600, 
    pool_pre_ping=True
)

# دالة جلب الاتصال المعتمدة على الـ engine المطور مباشرة
def get_db_connection(include_db=True):
    try:
        return engine.raw_connection()
    except Exception as e:
        try:
            return mysql.connector.connect(
                host=MYSQL_HOST,
                user=MYSQL_USER,
                password=MYSQL_PASS,
                database=MYSQL_DB if include_db else None,
                port=MYSQL_PORT,
                connection_timeout=30,
                ssl_disabled=False
            )
        except Exception as err:
            st.error(f"❌ عذرًا، فشل الاتصال بقاعدة البيانات: {err}")
            return None

# ================== تهيئة وإنشاء الجداول تلقائياً ==================
@st.cache_resource
def init_db():
    conn = get_db_connection()
    if not conn:
        return
    c = conn.cursor()
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS settings (
            key_col VARCHAR(255) PRIMARY KEY,
            value TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(255) UNIQUE,
            password VARCHAR(255),
            role VARCHAR(50) DEFAULT 'employee',
            can_inventory TINYINT(1) DEFAULT 1,
            can_invoice TINYINT(1) DEFAULT 1,
            can_reports TINYINT(1) DEFAULT 1,
            can_settings TINYINT(1) DEFAULT 0,
            can_backup TINYINT(1) DEFAULT 0
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS projects (
            id INT AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(255) UNIQUE
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS project_permissions (
            id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(255),
            project_name VARCHAR(255)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS user_menu_permissions (
            username VARCHAR(255),
            menu_name VARCHAR(255)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS inventory (
            id INT AUTO_INCREMENT PRIMARY KEY,
            code VARCHAR(255),
            item VARCHAR(255),
            qty DOUBLE DEFAULT 0,
            unit VARCHAR(100),
            price DOUBLE DEFAULT 0,
            project VARCHAR(255),
            project_name VARCHAR(255),
            supplier VARCHAR(255),
            main_qty DOUBLE DEFAULT 0
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS inventory_logs (
            id INT AUTO_INCREMENT PRIMARY KEY,
            code VARCHAR(255),
            item VARCHAR(255),
            qty DOUBLE,
            project VARCHAR(255),
            supplier VARCHAR(255),
            date DATETIME
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS transactions (
            id INT AUTO_INCREMENT PRIMARY KEY,
            date DATETIME,
            doc_no VARCHAR(100),
            code VARCHAR(255),
            item VARCHAR(255),
            qty DOUBLE,
            type VARCHAR(50),
            person VARCHAR(255),
            project VARCHAR(255),
            unit VARCHAR(100),
            price DOUBLE,
            supplier VARCHAR(255)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS stock_audit (
            id INT AUTO_INCREMENT PRIMARY KEY,
            code VARCHAR(255),
            item VARCHAR(255),
            system_qty DOUBLE,
            real_qty DOUBLE,
            difference DOUBLE,
            audit_date DATETIME,
            user VARCHAR(255)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS stock_audit_log (
            id INT AUTO_INCREMENT PRIMARY KEY,
            audit_no VARCHAR(100),
            audit_date DATETIME
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS supplier_receipts (
            id INT AUTO_INCREMENT PRIMARY KEY,
            doc_no VARCHAR(100),
            supplier VARCHAR(255),
            project VARCHAR(255),
            date DATETIME,
            file_path TEXT,
            notes TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS equipment_custody (
            id INT AUTO_INCREMENT PRIMARY KEY,
            doc_no VARCHAR(100),
            recipient VARCHAR(255),
            national_id VARCHAR(100),
            project VARCHAR(255),
            item VARCHAR(255),
            qty DOUBLE,
            note TEXT,
            date DATETIME,
            status VARCHAR(50) DEFAULT 'Active'
        )""")
        # إنشاء حساب مدير افتراضي والمشاريع الأساسية إذا كانت القاعدة فارغة
        c.execute("SELECT COUNT(*) FROM users")
        if c.fetchone()[0] == 0:
            default_pw = bcrypt.hashpw("admin123".encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
            c.execute("""INSERT INTO users (username, password, role, can_inventory, can_invoice, can_reports, can_settings, can_backup)
                         VALUES ('admin', %s, 'admin', 1, 1, 1, 1, 1)""", (default_pw,))
            c.execute("INSERT IGNORE INTO projects (name) VALUES ('Main Warehouse'), ('Mayasem- مياسم')")
            c.execute("INSERT INTO project_permissions (username, project_name) VALUES ('admin', 'Main Warehouse'), ('admin', 'Mayasem- مياسم')")
        conn.commit()
    except Exception as e:
        st.error(f"DB Init Error: {e}")
    finally:
        c.close()
        conn.close()

init_db()

# ================== تهيئة الخطوط والستايلات ==================
style_normal = ParagraphStyle("NormalFont", fontName="Helvetica", fontSize=10, alignment=1)
style_h1 = ParagraphStyle("H1", fontName="Helvetica", fontSize=18, alignment=1, spaceAfter=20, textColor=colors.blue)
style_sign = ParagraphStyle("Sign", fontName="Helvetica", fontSize=11, alignment=2)

try:
    # 1. البحث عن الخط في المجلد الحالي للمستودع (مناسب للسحاب)
    font_path = "arial.ttf"
    
    # 2. خطوة احتياطية إذا كنت تجرّب الكود محلياً على الويندوز
    if not os.path.exists(font_path) and platform.system() == "Windows":
        font_path = r"C:\Windows\Fonts\arial.ttf"
    
    # 3. تسجيل الخط وتفعيله
    if os.path.exists(font_path):
        pdfmetrics.registerFont(TTFont("ArabicFont", font_path))
        style_normal.fontName = "ArabicFont"
        style_h1.fontName = "ArabicFont"
        style_sign.fontName = "ArabicFont"
    else:
        # تحذير ذكي بدلاً من st.error لحماية التطبيق من الإغلاق والانهيار الكامل
        st.warning("⚠️ لم يتم العثور على ملف arial.ttf في السحاب، سيتم استخدام الخط الافتراضي مؤقتاً لتوليد الـ PDF.")
except Exception as e:
    st.write(f"⚠️ تنبيه بخصوص الخطوط: {e}")

UPLOAD_FOLDER = "supplier_uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ================== الدوال المساعدة (Helper Functions) ==================
def ar(text):
    try:
        reshaped_text = arabic_reshaper.reshape(str(text))
        bidi_text = get_display(reshaped_text)
        return bidi_text
    except: return str(text)

def t(en_text, ar_text):
    return ar_text if st.session_state.get("lang") == "ar" else en_text

def resource_path(relative_path):
    if not relative_path: return ""
    return os.path.join("assets", relative_path)
def get_all_users_list():
    conn = get_db_connection()
    c = conn.cursor()
    c.execute("SELECT username FROM users ORDER BY username")
    users = [row[0] for row in c.fetchall()] 
    conn.close()
    return users

def get_system_projects():
    conn = get_db_connection()
    c = conn.cursor()
    # جلب المشاريع من جدول الصلاحيات الحالي
    c.execute("SELECT DISTINCT project_name FROM project_permissions")
    projs = [row[0] for row in c.fetchall()]
    conn.close()
    return projs
# ➕ إضافة مشروع جديد
# =====================================================
# ➕ إضافة مشروع جديد ومنح الصلاحية لجميع المستخدمين وتحديث القائمة
# =====================================================
def add_project(project_name):
    try:
        conn = get_db_connection()
        c = conn.cursor()

        # 1. جلب قائمة بجميع المستخدمين المسجلين في النظام حالياً
        c.execute("SELECT username FROM users")
        all_users = [row[0] for row in c.fetchall()]

        # 2. إضافة المشروع لجدول الصلاحيات لكل مستخدم لكي يظهر للجميع في صفحة الصرف
        for user in all_users:
            # التحقق أولاً منعاً للتكرار
            c.execute(
                "SELECT 1 FROM project_permissions WHERE username = %s AND project_name = %s",
                (user, project_name)
            )
            if not c.fetchone():
                c.execute(
                    "INSERT INTO project_permissions (username, project_name) VALUES (%s, %s)",
                    (user, project_name)
                )

        conn.commit()
        conn.close()

        # 3. 💡 هام جداً: تفريغ الكاش الخاص بـ Streamlit لكي تظهر البيانات فوراً بدون إعادة تشغيل
        st.cache_data.clear()

        return True

    except Exception as e:
        print(f"Add Project Error: {e}")
        return False
def generate_custody_pdf_web(recipient, national_id, project, doc_no, title, items_list):
    import io
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_JUSTIFY

    buffer = io.BytesIO()
    try:
        cpdf = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=1.5*cm,
            leftMargin=1.5*cm,
            topMargin=1.5*cm,
            bottomMargin=1.5*cm
        )
        elements = []
        style_normal = getSampleStyleSheet()['Normal']

        # --- 1. إعدادات الهيدر (الشعار والشركة) لقراءة السحاب المباشرة ---
        company = get_setting("company") or ""
        addr1 = get_setting("addr1") or ""
        
        # 1. تحديد مسار ملف الشعار السحابي الثابت مباشرة
        logo_path = "logo.png"
        
        # 2. قراءة وتحديد مسار الشعار المائي الثابت
        watermark_path_db = "watermark.png"
        
        # 3. إنشاء عنصر الشعار للفاتورة إذا كان ملف الصورة متواجداً في جذر المشروع
        logo = RLImage(logo_path, 2.8*cm, 2.8*cm) if os.path.exists(logo_path) else ""

        header_style = ParagraphStyle('HeaderStyle', parent=style_normal, fontName='ArabicFont', fontSize=18, alignment=TA_CENTER)
        header_data = [[logo, Paragraph(ar(company), header_style), ""]]
        header_table = Table(header_data, colWidths=[3*cm, 12*cm, 3*cm])
        elements.append(header_table)
        elements.append(Paragraph(ar(addr1), ParagraphStyle('Addr', fontName='ArabicFont', fontSize=11, alignment=TA_CENTER, textColor=colors.grey)))
        elements.append(Spacer(1, 15))

        # --- 2. عنوان السند وبيانات المستلم ---
        elements.append(Paragraph(ar(title), ParagraphStyle('Title', fontName='ArabicFont', fontSize=20, alignment=TA_CENTER, textColor=colors.HexColor("#0A4D68"))))
        elements.append(Spacer(1, 10))

        info_style = ParagraphStyle('Info', fontName='ArabicFont', fontSize=11, alignment=TA_RIGHT)
        info_data = [
            [Paragraph(f"{doc_no}", info_style), Paragraph(ar("رقم السند / Doc No"), info_style)],
            [Paragraph(ar(recipient), info_style), Paragraph(ar("اسم المستلم / Name"), info_style)],
            [Paragraph(f"{national_id}", info_style), Paragraph(ar("رقم الهوية / ID No"), info_style)],
            [Paragraph(ar(project), info_style), Paragraph(ar("المشروع / Project"), info_style)]
        ]
        info_table = Table(info_data, colWidths=[13*cm, 4*cm])
        info_table.setStyle(TableStyle([('LINEBELOW', (0,0), (-1,-1), 0.3, colors.lightgrey), ('BOTTOMPADDING', (0,0), (-1,-1), 6)]))
        elements.append(info_table)
        elements.append(Spacer(1, 20))

        # --- 3. جدول المعدات (10 صفوف) ---
        table_data = [[ar("الملاحظات / Note"), ar("الكمية / Qty"), ar("المعدة / Item"), ar("م")]]
        for i, itm in enumerate(items_list, 1):
            table_data.append([ar(itm.get('note', '')), str(itm['qty']), ar(itm['item']), str(i)])

        for _ in range(max(0, 11 - len(table_data))):
            table_data.append(["", "", "", ""])

        items_table = Table(table_data, colWidths=[6*cm, 2.5*cm, 7.5*cm, 1*cm])
        items_table.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#0A4D68")),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('FONTNAME', (0,0), (-1,-1), 'ArabicFont'),
            ('GRID', (0,0), (-1,-1), 0.3, colors.lightgrey),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('ROWHEIGHT', (0,0), (-1,-1), 22),
        ]))
        elements.append(items_table)
        elements.append(Spacer(1, 15))

        # --- 4. ⚖️ التعهد القانوني (Legal Declaration) ---
        style_legal = ParagraphStyle('Legal', parent=style_normal, fontName='ArabicFont', fontSize=9, leading=11, alignment=TA_JUSTIFY)
        legal_text = (
            "أقر أنا الموقع أدناه باستلامي العهدة المذكورة أعلاه بحالة جيدة، وأتعهد بالحفاظ عليها وإعادتها فور طلبها. "
            "وفي حالة عدم إرجاعها أو تلفها، أفوض الشركة باتخاذ اللازم نحو خصم القيمة التي تقدرها مقابل العهدة من مستحقاتي لديها دون أي اعتراض مني. <br/><br/>"
            "I, the undersigned, acknowledge receiving the items in good condition. I pledge to maintain and return them upon request. "
            "In case of loss or damage, I authorize the company to deduct the estimated value from my dues without any objection."
        )
        elements.append(Paragraph(ar(legal_text), style_legal))
        elements.append(Spacer(1, 20))

        # --- 5. التوقيع ---
        elements.append(Paragraph(ar("توقيع المستلم / Signature: ________________________________"), info_style))

        # --- 6. دالة العلامة المائية (إصلاح خطأ الحساب) ---
        def add_watermark(canvas, doc):
            canvas.saveState()
            try:
                w, h = A4

                # 🔹 قراءة ملف الشعار المائي السحابي المحدث مباشرة
                watermark_path = "watermark.png"

                if os.path.exists(watermark_path):
                    # ضبط الشفافية لتكون خفيفة (10%) حتى لا تخفي كتابة الجدول
                    canvas.setFillAlpha(0.10)
                    canvas.drawImage(
                        watermark_path,
                        w/2 - 7*cm,
                        h/2 - 7*cm,
                        width=14*cm,
                        height=14*cm,
                        preserveAspectRatio=True,
                        mask='auto'
                    )

                # ✅ النص المائي الموحد أسفل الصفحة
                canvas.setFillAlpha(0.25)
                canvas.setFillColorRGB(0.6, 0.6, 0.6)
                canvas.setFont("Helvetica-Bold", 18)
                canvas.drawCentredString(
                    w / 2,        # منتصف الصفحة أفقياً
                    1.5 * cm,     # ارتفاع 1.5 سم من الأسفل
                    "TALAL STORE"
                )

            except Exception as e:
                print("Watermark error:", e)

            canvas.restoreState()
        cpdf.build(elements, onFirstPage=add_watermark, onLaterPages=add_watermark)
        buffer.seek(0)
        return buffer

    except Exception as e:
        print(f"Error PDF: {e}")
        return None


@st.cache_data(ttl=120)
def get_user_menu_perms(user):
    conn = get_db_connection()
    c = conn.cursor()
    # إنشاء الجدول إذا لم يكن موجوداً لتجنب خطأ البرمجة
    c.execute("CREATE TABLE IF NOT EXISTS user_menu_permissions (username VARCHAR(255), menu_name VARCHAR(255))")
    c.execute("SELECT menu_name FROM user_menu_permissions WHERE username=%s", (user,))
    res = [row[0] for row in c.fetchall()]
    conn.close()
    return res
    


@st.cache_data(ttl=60)
def get_user_projects(username):
    try:
        conn = get_db_connection()
        # نستخدم dictionary=False لضمان الحصول على tuples بسيطة
        cursor = conn.cursor(dictionary=False) 
        
        query = """
            SELECT DISTINCT TRIM(project_name) AS p_name
            FROM project_permissions
            WHERE username=%s
            ORDER BY p_name
        """
        cursor.execute(query, (username,))
        rows = cursor.fetchall()
        conn.close()
        
        # استخراج الاسم الأول من كل صف (row[0])
        projects = [row[0] for row in rows if row and row[0]]
        return projects
        
    except Exception as e:
        st.error(f"خطأ في جلب المشاريع: {e}")
        return []
@st.cache_data(ttl=120)
def get_setting(k):
    try:
        df = pd.read_sql(f"SELECT value FROM settings WHERE key_col='{k}'", engine)
        return df['value'].iloc[0] if not df.empty else ""
    except: return ""
@st.cache_data(ttl=120)
def set_setting(k, v):
    conn = get_db_connection()
    if not conn: return
    c = conn.cursor()
    try:
        c.execute("INSERT INTO settings (key_col, value) VALUES (%s, %s) ON DUPLICATE KEY UPDATE value = VALUES(value)", (k, str(v)))
        conn.commit()
    finally: c.close(); conn.close()
def generate_audit_number():
    from datetime import datetime

    year = datetime.now().year

    result = pd.read_sql(
        "SELECT COUNT(*) as total FROM stock_audit_log WHERE YEAR(audit_date)=%s",
        engine,
        params=(year,)
    )

    count = int(result.iloc[0]["total"]) + 1

    return f"AUD-{year}-{str(count).zfill(4)}"
@st.cache_data(ttl=60)
def get_projects_list():
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 1. جلب المشاريع من جدول المشاريع الرئيسي
        cursor.execute("SELECT DISTINCT TRIM(name) FROM projects")
        rows_projects = cursor.fetchall()
        
        # 2. جلب المشاريع المسجلة للمواد داخل المخزن
        cursor.execute("SELECT DISTINCT TRIM(project_name) FROM inventory WHERE project_name IS NOT NULL")
        rows_inventory = cursor.fetchall()
        
        conn.close()
        
        # دمج القائمتين وتنظيف الأسماء لعدم التكرار
        all_projects = set()
        for row in rows_projects:
            if row and row[0]: all_projects.add(str(row[0]).strip())
        for row in rows_inventory:
            if row and row[0]: all_projects.add(str(row[0]).strip())
            
        # 🌟 التأكد من إضافة الاسم بالصيغة الدقيقة للمشروع
        target_name = "Mayasem- مياسم"
        if target_name not in all_projects:
            all_projects.add(target_name)
            
        # تحويلها إلى قائمة مرتبة أبجدياً
        projects = sorted(list(all_projects))
        
        # ترتيب القائمة ليكون المخزن الرئيسي في البداية دائماً
        if "Main Warehouse" in projects:
            projects.remove("Main Warehouse")
        projects.insert(0, "Main Warehouse")
            
        return projects
    except Exception as e:
        print(f"Error in get_projects_list: {e}")
        return ["Main Warehouse", "Mayasem- مياسم"]

# تحميل اللغة عند بداية التشغيل
if "lang" not in st.session_state:
    st.session_state["lang"] = get_setting("lang") or "en"

def update_or_insert_inventory(code, item, qty, unit, price, project, supplier, main_qty):
    conn = get_db_connection()
    if conn is None: return
    c = conn.cursor()
    try:
        code = str(code).strip()
        c.execute("SELECT id, qty, main_qty FROM inventory WHERE code=%s", (code,))
        row = c.fetchone()
        if row:
            inv_id, old_qty_db, old_main_db = row
            new_qty = (float(old_qty_db) if old_qty_db else 0.0) + float(qty)
            new_main = (float(old_main_db) if old_main_db else 0.0) + float(main_qty)
            c.execute("""UPDATE inventory SET item=%s, qty=%s, unit=%s, price=%s, project=%s, supplier=%s, main_qty=%s
                         WHERE id=%s""", (item, new_qty, unit, price, project, supplier, new_main, inv_id))
        else:
            c.execute("""INSERT INTO inventory (code, item, qty, unit, price, project, supplier, main_qty)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (code, item, qty, unit, price, project, supplier, main_qty))
        
        # تسجيل الحركة في جدول السجلات
        c.execute("""INSERT INTO inventory_logs (code, item, qty, project, supplier, date)
                     VALUES (%s, %s, %s, %s, %s, NOW())""", (code, item, qty, project, supplier))
        conn.commit()
    except mysql_error as e: 
        conn.rollback()
        st.error(t(f"Database Error: {e}", f"خطأ في قاعدة البيانات: {e}"))
    finally:
        c.close(); conn.close()
# ================== الجزء 2 من 4: إدارة البيانات والمستخدمين ==================
def perform_stock_audit(code, real_qty):

    conn = get_db_connection()
    if not conn:
        return

    c = conn.cursor()

    try:
        c.execute("SELECT item, qty FROM inventory WHERE code=%s", (code,))
        row = c.fetchone()

        if not row:
            st.error("Code not found")
            return

        item, system_qty = row
        system_qty = float(system_qty)
        real_qty = float(real_qty)

        difference = real_qty - system_qty

        # تحديث المخزون للكمية الفعلية
        c.execute("UPDATE inventory SET qty=%s WHERE code=%s",
                  (real_qty, code))

        # تسجيل حركة تعديل
        adj_type = "IN-ADJ" if difference > 0 else "OUT-ADJ"

        if difference != 0:
            c.execute("""
                INSERT INTO transactions
                (date, code, item, qty, type, person, project, unit, price, supplier)
                SELECT %s, code, item, %s, %s, %s, project, unit, price, supplier
                FROM inventory WHERE code=%s
            """,
            (datetime.now().strftime("%Y-%m-%d %H:%M"),
             abs(difference),
             adj_type,
             "STOCK-AUDIT",
             code))

        # تسجيل في جدول الجرد
        c.execute("""
            INSERT INTO stock_audit
            (code, item, system_qty, real_qty, difference, audit_date, user)
            VALUES (%s,%s,%s,%s,%s,NOW(),%s)
        """,
        (code, item, system_qty, real_qty, difference,
         st.session_state['user_role']))

        conn.commit()
        st.success("✅ Stock audit completed successfully")

    except Exception as e:
        conn.rollback()
        st.error(f"Audit failed: {e}")

    finally:
        c.close()
        conn.close()

def import_excel_web(uploaded_file, target_project="Main Warehouse"):
    if uploaded_file is None:
        return
    try:
        df = pd.read_excel(uploaded_file)
        required = ['code', 'item', 'qty', 'unit', 'price', 'project', 'supplier', 'main_qty']
        if not all(col in df.columns for col in required):
            st.error(t(f"❌ Import error: File must contain columns: {str(required)}", f"❌ خطأ استيراد: يجب أن يحتوي الملف على الأعمدة: {str(required)}"))
            return

        conn = get_db_connection()
        if not conn:
            return
        c = conn.cursor()
        success_count = 0

        for _, row in df.iterrows():
            code = str(row['code']).strip()
            if not code or code == 'nan':
                continue
            item = str(row['item']).strip()
            qty = float(row['qty']) if pd.notna(row['qty']) else 0.0
            unit = str(row['unit']).strip() if pd.notna(row['unit']) else ""
            price = float(row['price']) if pd.notna(row['price']) else 0.0
            proj = str(row['project']).strip() if pd.notna(row['project']) and str(row['project']).strip() else target_project
            supplier = str(row['supplier']).strip() if pd.notna(row['supplier']) else ""
            main_qty = float(row['main_qty']) if pd.notna(row['main_qty']) else 0.0

            c.execute("SELECT id, qty, main_qty FROM inventory WHERE code=%s AND (project=%s OR project_name=%s)", (code, proj, proj))
            existing = c.fetchone()
            if existing:
                inv_id, old_qty, old_main = existing
                new_qty = (float(old_qty) if old_qty else 0.0) + qty
                new_main = (float(old_main) if old_main else 0.0) + main_qty
                c.execute("""UPDATE inventory SET item=%s, qty=%s, unit=%s, price=%s, project=%s, project_name=%s, supplier=%s, main_qty=%s
                             WHERE id=%s""", (item, new_qty, unit, price, proj, proj, supplier, new_main, inv_id))
            else:
                c.execute("""INSERT INTO inventory (code, item, qty, unit, price, project, project_name, supplier, main_qty)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (code, item, qty, unit, price, proj, proj, supplier, main_qty))

            c.execute("""INSERT INTO inventory_logs (code, item, qty, project, supplier, date)
                         VALUES (%s, %s, %s, %s, %s, NOW())""", (code, item, qty, proj, supplier))
            success_count += 1

        conn.commit()
        c.close()
        conn.close()
        st.cache_data.clear()
        st.success(t(f"✅ {success_count} items imported successfully.", f"✅ تم استيراد {success_count} بند بنجاح."))
    except Exception as e:
        st.error(t(f"❌ Failed to read Excel file: {e}", f"❌ فشل قراءة ملف الإكسل: {e}"))

def delete_inventory_item_web(code):
    conn = get_db_connection()
    if not conn: return
    c = conn.cursor()
    try:
        c.execute("DELETE FROM inventory WHERE code=%s", (code,))
        conn.commit()
        st.success(t(f"✅ Item {code} deleted successfully.", f"✅ تم حذف الصنف {code} بنجاح."))
    except Exception as e:
        st.error(t(f"❌ Deletion failed: {e}", f"❌ فشل الحذف: {e}"))
    finally:
        c.close(); conn.close()

# 🔹 دالة جديدة لحذف كامل المخزن دفعة واحدة
def delete_all_inventory_web():
    conn = get_db_connection()
    if not conn: return
    c = conn.cursor()
    try:
        c.execute("TRUNCATE TABLE inventory") # أو DELETE FROM inventory
        conn.commit()
        st.success(t("✅ Entire inventory cleared successfully.", "✅ تم مسح وتفريغ المخزن بالكامل بنجاح."))
    except Exception as e:
        st.error(t(f"❌ Failed to clear inventory: {e}", f"❌ فشل حذف الكل: {e}"))
    finally:
        c.close(); conn.close()

def add_user_web_ui():
    st.subheader(t("Add New User", "إضافة مستخدم جديد"))
    with st.form("new_user_form"):
        col1, col2 = st.columns(2)
        with col1: u_ent = st.text_input(t("Username", "اسم المستخدم"))
        with col2: p_ent = st.text_input(t("Password", "كلمة المرور"), type="password")
        r_cb = st.selectbox(t("Role", "الرتبة"), ["admin", "employee"], index=1)
        st.markdown(t("**Access Permissions:**", "**صلاحيات الوصول:**"))
        perms = {
            "inv": st.checkbox(t("Manage Inventory", "إدارة المخزن"), value=True),
            "bill": st.checkbox(t("Issue Invoices", "إصدار فواتير"), value=True),
            "rep": st.checkbox(t("View Reports", "عرض التقارير"), value=True),
            "set": st.checkbox(t("System Settings", "إعدادات النظام"), value=False),
            "bak": st.checkbox(t("Backup", "النسخ الاحتياطي"), value=False)
        }
        submitted = st.form_submit_button(t("Save New User", "حفظ المستخدم الجديد"))
        if submitted:
            if not u_ent or not p_ent:
                st.warning(t("Username and password must be filled", "يجب تعبئة الاسم وكلمة المرور"))
                return
            conn = get_db_connection(); c = conn.cursor()
            try:
                c.execute("SELECT username FROM users WHERE username=%s", (u_ent,))
                if c.fetchone():
                    st.error(t("Username already exists", "اسم المستخدم موجود بالفعل"))
                    return
                query = """INSERT INTO users (username, password, role, can_inventory, can_invoice, can_reports, can_settings, can_backup) 
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"""
                hashed_pwd = bcrypt.hashpw(p_ent.encode(), bcrypt.gensalt()).decode()

                values = (
                    u_ent,
                    hashed_pwd,
                    r_cb,
                    perms["inv"],
                    perms["bill"],
                    perms["rep"],
                    perms["set"],
                    perms["bak"]
                )

                c.execute(query, values)
                conn.commit()
                st.success(t(f"Added {u_ent} successfully.", f"تمت إضافة {u_ent} بنجاح."))
            except Exception as e:
                st.error(t(f"Database Error: {e}", f"خطأ في قاعدة البيانات: {e}"))
            finally:
                c.close(); conn.close()

def upload_generic_web(key, uploaded_file):
    """رفع الملفات (الشعارات) وحفظ مسارها في الإعدادات"""
    if uploaded_file is not None:
        file_path = os.path.join(ASSETS_DIR, f"{key}_{uploaded_file.name}")
        with open(file_path, "wb") as f:
            f.write(uploaded_file.getbuffer())
        # حفظ اسم الملف فقط في قاعدة البيانات
        set_setting(key, f"{key}_{uploaded_file.name}")
        st.success(t(f"✅ {key} updated successfully.", f"✅ تم تحديث {key} بنجاح."))
# ================== الجزء 3 من 4: حفظ الفاتورة وتوليد الـ PDF الاحترافي ==================

def save_invoice_web(recipient, project_name, cart):
    """
    حفظ الفاتورة وخصم الكميات مع مراقبة المشروع لضمان دقة المخزون
    """
    if not cart: 
        st.warning(t("⚠️ Cart is empty.", "⚠️ العربة فارغة."))
        return False
        
    conn = get_db_connection()
    c = conn.cursor(dictionary=True, buffered=True)
    
    try:
        last_val = get_setting("last_inv")
        invoice_no = int(last_val if last_val and str(last_val).isdigit() else 1000) + 1
        
        for entry in cart:
            code = entry.get('code')
            item = entry.get('item')
            # المشروع الأصلي الذي سُحبت منه المادة (قد يكون Main Warehouse أو مشروع محدد)
            item_source_proj = entry.get('project') 
            qty = float(entry.get('qty', 0))

            # 1️⃣ التحقق من الكمية في المشروع المحدد (المصدر)
            c.execute("""
                SELECT qty FROM inventory 
                WHERE code=%s AND (project=%s OR project_name=%s)
            """, (code, item_source_proj, item_source_proj))
            
            res = c.fetchone()
            current_qty = float(res['qty']) if res else 0.0

            if qty > current_qty:
                st.error(t(
                    f"❌ Insufficient qty for {item} in {item_source_proj}.",
                    f"❌ كمية {item} غير كافية في {item_source_proj}."
                ))
                conn.rollback()
                return False

            # 2️⃣ التحديث: الخصم من المشروع المصدر حصراً
            c.execute("""
                UPDATE inventory SET qty = qty - %s 
                WHERE code=%s AND (project=%s OR project_name=%s)
            """, (qty, code, item_source_proj, item_source_proj))

            # 3️⃣ تسجيل الحركة
            c.execute("""
                INSERT INTO transactions
                (date, doc_no, code, item, qty, type, person, project, unit, price, supplier)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                datetime.now(), invoice_no, code, item, qty, "OUT",
                recipient, project_name, # المشروع المستلم للفاتورة
                entry.get('unit'), entry.get('price'), entry.get('supplier')
            ))
        
        conn.commit()
        set_setting("last_inv", str(invoice_no))
        return True

    except Exception as e:
        if conn: conn.rollback()
        st.error(f"❌ Database Error: {e}")
        return False
    finally:
        if c: c.close()
        if conn: conn.close()
def draw_watermark(canvas, doc):
    watermark_path = "watermark.png"
    if os.path.exists(watermark_path):
        canvas.saveState()
        # ضبط الشفافية لتكون خفيفة جداً حتى لا تغطي على أرقام الجدول (0.1 تعني شفافية 10%)
        canvas.setFillAlpha(0.1)
        canvas.setStrokeAlpha(0.1)
        
        # رسم الشعار المائي في منتصف الصفحة A4 تماماً (العرض 21 سم، الارتفاع 29.7 سم)
        # يمكنك ضبط المقاسات (width, height) لتناسب رغبتك (هنا تم ضبطها 10 سم * 10 سم)
        canvas.drawImage(watermark_path, 5.5*cm, 10*cm, width=10*cm, height=10*cm, mask='auto')
        canvas.restoreState()


def generate_issue_pdf_web(recipient, project, doc_no, title, cart_items_list, save_path=None):

    buffer = io.BytesIO()

    try:
        cpdf = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=1.5*cm,
            leftMargin=1.5*cm,
            topMargin=1.5*cm,
            bottomMargin=1.5*cm
        )

        elements = []

        # =========================
        # 🔷 Header Section
        # =========================
        company = get_setting("company") or ""
        addr1 = get_setting("addr1") or ""
        
        # 1. تحديد اسم ملف الشعار الثابت والموحد السحابي مباشرة
        logo_path = "logo.png"
        
        # 2. إنشاء عنصر الشعار للفاتورة إذا كان الملف موجوداً في جذر المشروع
        logo = RLImage(logo_path, 2.8*cm, 2.8*cm) if os.path.exists(logo_path) else ""

        # 3. معالجة الشعار المائي بنفس الطريقة الثابتة
        watermark_path = "watermark.png"
        watermark_path_db = watermark_path if os.path.exists(watermark_path) else ""


        style_company = ParagraphStyle(
            'CompanyStyle',
            parent=style_normal,
            fontName='ArabicFont',
            fontSize=18,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#003366"),
            spaceAfter=4
        )

        style_address = ParagraphStyle(
            'AddressStyle',
            parent=style_normal,
            fontName='ArabicFont',
            fontSize=11,
            alignment=TA_CENTER,
            textColor=colors.grey
        )

        header_data = [
            [logo,
             Paragraph(ar(company), style_company),
             ""]
        ]

        header_table = Table(header_data, colWidths=[3*cm, 12*cm, 3*cm])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE')
        ]))

        elements.append(header_table)
        elements.append(Paragraph(ar(addr1), style_address))
        elements.append(Spacer(1, 20))

        # =========================
        # 🔷 Invoice Title
        # =========================

        style_title = ParagraphStyle(
            'InvoiceTitle',
            parent=style_normal,
            fontName='ArabicFont',
            fontSize=20,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#0A4D68"),
            spaceAfter=15
        )

        elements.append(Paragraph(ar(title), style_title))
        elements.append(Spacer(1, 10))

        # =========================
        # 🔷 Info Section (Professional Layout)
        # =========================

        style_info_right = ParagraphStyle(
            'InfoRight',
            parent=style_normal,
            alignment=TA_RIGHT,
            fontName='ArabicFont',
            fontSize=11,
        )

        style_info_left = ParagraphStyle(
            'InfoLeft',
            parent=style_normal,
            alignment=TA_LEFT,
            fontName='ArabicFont',
            fontSize=11,
        )

        info_data = [
            [
                Paragraph("Invoice No", style_info_left),
                Paragraph(f"{doc_no}", ParagraphStyle(
                    'CenterInfo',
                    parent=style_normal,
                    alignment=TA_CENTER,
                    fontName='ArabicFont',
                    fontSize=12,
                )),
                Paragraph(ar("رقم السند"), style_info_right),
            ],
            [
                Paragraph("Recipient", style_info_left),
                Paragraph(ar(recipient), ParagraphStyle(
                    'CenterInfo2',
                    parent=style_normal,
                    alignment=TA_CENTER,
                    fontName='ArabicFont',
                    fontSize=12,
                )),
                Paragraph(ar("المستلم"), style_info_right),
            ],
            [
                Paragraph("Project", style_info_left),
                Paragraph(ar(project), ParagraphStyle(
                    'CenterInfo3',
                    parent=style_normal,
                    alignment=TA_CENTER,
                    fontName='ArabicFont',
                    fontSize=12,
                )),
                Paragraph(ar("المشروع"), style_info_right),
            ],
            [
                Paragraph("Date", style_info_left),
                Paragraph(datetime.now().strftime('%Y-%m-%d'), ParagraphStyle(
                    'CenterInfo4',
                    parent=style_normal,
                    alignment=TA_CENTER,
                    fontName='ArabicFont',
                    fontSize=12,
                )),
                Paragraph(ar("التاريخ"), style_info_right),
            ],
        ]

        info_table = Table(info_data, colWidths=[5.5*cm, 6*cm, 5.5*cm])

        info_table.setStyle(TableStyle([
            ('LINEBELOW', (0,0), (-1,-1), 0.3, colors.lightgrey),
            ('BOTTOMPADDING', (0,0), (-1,-1), 10),
            ('TOPPADDING', (0,0), (-1,-1), 10),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ]))


        elements.append(info_table)
        elements.append(Spacer(1, 25))

        # =========================
        # =========================
        # 🔷 Items Table (تعديل القراءة لتناسب القاموس)
        # =========================
        table_data = [[
            "Code / " + ar("الكود"),
            "Item / " + ar("المادة"),
            "Unit / " + ar("الوحدة"),
            "Qty / " + ar("الكمية"),
            "Project / " + ar("المشروع")
        ]]

        for entry in cart_items_list:
            # استخراج البيانات من القاموس بأمان
            code     = entry.get('code', '')
            item     = entry.get('item', '')
            proj_row = entry.get('project', '')
            qty      = entry.get('qty', 0)
            unit     = entry.get('unit', '')

            table_data.append([
                Paragraph(ar(str(code)), ParagraphStyle('p', fontName='ArabicFont', fontSize=10, alignment=1)),
                Paragraph(ar(str(item)), ParagraphStyle('p', fontName='ArabicFont', fontSize=10, alignment=1)),
                Paragraph(ar(str(unit)), ParagraphStyle('p', fontName='ArabicFont', fontSize=10, alignment=1)),
                Paragraph(f"{float(qty):.2f}", ParagraphStyle('p', fontName='ArabicFont', fontSize=10, alignment=1)),
                Paragraph(ar(str(proj_row)), ParagraphStyle('p_project', fontName='ArabicFont', fontSize=10, alignment=1, wordWrap='CJK'))
            ])


        # إضافة صفوف فارغة إذا كانت أقل من 10
        for _ in range(max(0, 10 - len(cart_items_list))):
            table_data.append(["", "", "", "", ""])

        items_table = Table(
            table_data,
            colWidths=[3*cm, 6*cm, 2.5*cm, 2.5*cm, 3*cm]
        )

        items_table.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#0A4D68")),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('FONTNAME', (0,0), (-1,-1), 'ArabicFont'),
            ('FONTSIZE', (0,0), (-1,-1), 10),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
            ('GRID', (0,0), (-1,-1), 0.3, colors.lightgrey),
            ('ROWHEIGHT', (0,0), (-1,-1), 18),
        ]))

        elements.append(items_table)
        elements.append(Spacer(1, 40))
        # =========================
        # 🔷 Signature Section
        # =========================

        style_signature = ParagraphStyle(
            'SignStyle',
            parent=style_normal,
            fontName='ArabicFont',
            fontSize=12,
            alignment=TA_RIGHT,
        )

        elements.append(Paragraph(ar("توقيع المستلم: ________________________________"), style_signature))


        # دالة العلامة المائية
        # =========================
        # 🔷 Watermark Function
        # =========================

        def add_watermark(canvas, doc):
            canvas.saveState()
            try:
                w, h = A4

                # 🔹 قراءة ملف الشعار المائي السحابي المحدث مباشرة
                watermark_path = "watermark.png"

                if os.path.exists(watermark_path):
                    # ضبط الشفافية لتكون خفيفة (10%) حتى لا تخفي كتابة الجدول
                    canvas.setFillAlpha(0.10)
                    canvas.drawImage(
                        watermark_path,
                        w/2 - 7*cm,
                        h/2 - 7*cm,
                        width=14*cm,
                        height=14*cm,
                        preserveAspectRatio=True,
                        mask='auto'
                    )

                # ✅ النص المائي الموحد أسفل الصفحة
                canvas.setFillAlpha(0.25)
                canvas.setFillColorRGB(0.6, 0.6, 0.6)
                canvas.setFont("Helvetica-Bold", 18)
                canvas.drawCentredString(
                    w / 2,        # منتصف الصفحة أفقياً
                    1.5 * cm,     # ارتفاع 1.5 سم من الأسفل
                    "TALAL STORE"
                )

            except Exception as e:
                print("Watermark error:", e)

            canvas.restoreState()



        # =========================
        # 🔷 Build PDF
        # =========================

        cpdf.build(
            elements,
            onFirstPage=add_watermark,
            onLaterPages=add_watermark
        )
        
        if save_path:
            with open(save_path, 'wb') as f:
                f.write(buffer.getbuffer())
            
            # **منطق الفتح التلقائي الجديد:**
            if sys.platform.startswith('darwin'): # macOS
                subprocess.Popen(['open', save_path])
            elif sys.platform.startswith('win'): # Windows
                os.startfile(save_path)
            elif sys.platform.startswith('linux'): # Linux
                subprocess.Popen(['xdg-open', save_path])
        
        buffer.seek(0)
        return buffer

    except Exception as e:
        print(f"Error generating PDF or opening file: {e}")
        return None
def backup_database_web():
    backup_dir = "backups"
    os.makedirs(backup_dir, exist_ok=True)

    file_name = f"Backup_{datetime.now().strftime('%Y%m%d_%H%M')}.sql"
    file_path = os.path.join(backup_dir, file_name)

    try:
        mysqldump_path = shutil.which("mysqldump")

        if not mysqldump_path:
            st.error("mysqldump not found. Please check PATH.")
            return

        # تمرير كلمة المرور عبر متغير بيئة (بدون تحذير)
        env = os.environ.copy()
        env["MYSQL_PWD"] = MYSQL_PASS

        subprocess.run([
            mysqldump_path,
            "-h", MYSQL_HOST,
            "-u", MYSQL_USER,
            MYSQL_DB
        ],
        stdout=open(file_path, 'w'),
        check=True,
        env=env)

        with open(file_path, "rb") as f:
            st.download_button(
                "📥 Download Backup File",
                f.read(),
                file_name=file_name,
                mime="application/sql"
            )

        st.success("✅ Backup created successfully")

    except Exception as e:
        st.error(str(e))

# تعيين اللغة الافتراضية عند التشغيل لأول مرة
if get_setting("lang") == "":
    set_setting("lang", "ar")

st.set_page_config(page_title=t("Al-Rajhi 2026 System - Web", "نظام الراجحي 2026 - ويب"), layout="wide")

# تهيئة متغيرات الجلسة
if 'logged_in' not in st.session_state: st.session_state['logged_in'] = False
if 'user_role' not in st.session_state: st.session_state['user_role'] = None
if 'cart_items' not in st.session_state: st.session_state['cart_items'] = []
# 💡 متغيّر لحفظ بيانات الـ PDF المؤقتة لزر التحميل 💡
if 'last_pdf' not in st.session_state: st.session_state['last_pdf'] = None
if 'username' not in st.session_state:
    st.session_state['username'] = ""
 


# =========================
# 🔐 PREMIUM 2026 LOGIN
# ======# --- شاشة تسجيل الدخول المعدلة ---
if not st.session_state.get('logged_in', False):

    if "login_attempts" not in st.session_state:
        st.session_state["login_attempts"] = 0

    # CSS محسّن لربط المكونات
    st.markdown("""
    <style>
    .stApp { background: linear-gradient(135deg, #0A4D68, #088395); }
    
    /* تنسيق حاوية الدخول الرئيسية */
    [data-testid="stVerticalBlock"] > div:has(div.login-header) {
        background: rgba(255, 255, 255, 0.1);
        backdrop-filter: blur(20px);
        padding: 40px;
        border-radius: 25px;
        box-shadow: 0 15px 35px rgba(0,0,0,0.3);
        max-width: 450px;
        margin: auto;
        color: white;
    }
    .welcome-title { font-size: 22px; font-weight: bold; margin-top: 15px; text-align: center;}
    .welcome-subtitle { font-size: 15px; opacity: 0.85; margin-bottom: 25px; text-align: center;}
    
    /* تعديل مظهر المدخلات */
    input { border-radius: 12px !important; }
    div[data-testid="stButton"] button {
        background: #FFD369 !important;
        color: black !important;
        border-radius: 12px !important;
        height: 3em !important;
        font-weight: bold !important;
    }
    </style>
    """, unsafe_allow_html=True)

    # استخدام حاوية (Container) لتوسيط المحتوى
    with st.container():
        st.markdown('<div class="login-header"></div>', unsafe_allow_html=True)
        
        # الشعار
        logo_path = os.path.join(os.getcwd(), "uploads", "logo.png")
        if os.path.exists(logo_path):
            st.image(logo_path, width=180)

        st.markdown("""
            <div class="welcome-title">مرحباً بكم في مستودع الراجحي للبناء والتعمير</div>
            <div class="welcome-subtitle">Welcome to Alrajhi Construction & Supply Warehouse</div>
        """, unsafe_allow_html=True)

        user = st.text_input("Username", key="login_user", placeholder="اسم المستخدم")
        pwd = st.text_input("Password", type="password", key="login_pass", placeholder="كلمة المرور")

        if st.button("Login", width='content'):
            if not user or not pwd:
                st.warning("Please enter username and password")
            else:
                conn = get_db_connection()
                if conn:
                    c = conn.cursor(dictionary=True)
                    try:
                        # 1. محاولة جلب المستخدم
                        c.execute("SELECT username, password, role FROM users WHERE username=%s", (user,))
                        result = c.fetchone()

                        if result:
                            stored_pwd = result['password']
                            is_correct = False
                            
                            # 2. التحقق من كلمة المرور (تشفير أو نص عادي)
                            try:
                                if bcrypt.checkpw(pwd.encode('utf-8'), stored_pwd.encode('utf-8')):
                                    is_correct = True
                            except ValueError:
                                if pwd == stored_pwd:
                                    is_correct = True

                            if is_correct:
                                st.session_state['logged_in'] = True
                                st.session_state['user_role'] = str(result['role']).lower()
                                st.session_state['username'] = result['username']
                                st.session_state["login_attempts"] = 0
                                st.rerun()
                            else:
                                st.session_state["login_attempts"] += 1
                                st.error("❌ بيانات الدخول غير صحيحة")
                        else:
                            st.error("❌ المستخدم غير موجود")

                    except Exception as e:
                        st.error(f"Error: {e}")
                    finally:
                        # إغلاق الاتصال دائماً في النهاية
                        c.close()
                        conn.close()
    


# --- واجهة النظام الرئيسية (بعد الدخول) ---
if st.session_state.get('logged_in', False):
    # جلب البيانات الحقيقية من قاعدة البيانات
    try:
        # حساب القيمة المالية (الكمية * السعر)
        df_inv = pd.read_sql("SELECT SUM(qty * price) as total_val, SUM(qty) as total_qty FROM inventory", engine)
        stock_value = df_inv['total_val'].iloc[0] or 0
        stock_units = df_inv['total_qty'].iloc[0] or 0
        
        # جلب عدد المستخدمين
        df_u = pd.read_sql("SELECT COUNT(*) as count FROM users", engine)
        user_count = df_u['count'].iloc[0] or 0
    except:
        stock_value, stock_units, user_count = 0, 0, 0

    # شريط علوي (Top Bar)
    st.markdown(f"""
        <div style="display: flex; justify-content: space-between; align-items: center; background: white; padding: 10px 20px; border-radius: 10px; margin-bottom: 25px; box-shadow: 0 2px 5px rgba(0,0,0,0.05);">
            <h4 style="margin:0;">🏢 {t('Management Dashboard', 'لوحة الإدارة')}</h4>
            <p style="margin:0;">👤 {st.session_state['username']} | <span style="color: green;">● Online</span></p>
        </div>
    """, unsafe_allow_html=True)
    
    # تقسيم الشاشة إلى لوحات معلومات (Dashboards)
    m1, m2, m3 = st.columns(3)
    
    # 1. إظهار الرصيد المالي (11 مليون+) للأدمن فقط، وللموظف يظهر عدد الوحدات
    if st.session_state.get('user_role') == 'admin':
        m1.metric(t("Stock Value", "قيمة المخزون"), f"{stock_value:,.2f} SAR")
    else:
        m1.metric(t("Inventory", "المخزون"), f"{stock_units:,.0f} Units")

    # 2. إظهار عدد الوحدات (426 ألف+) في الخانة الثانية
    m2.metric(t("Total Units", "إجمالي الوحدات"), f"{stock_units:,.0f}")
    
    # 3. عدد المستخدمين النشطين
    m3.metric(t("Active Users", "المستخدمين"), user_count, "Live")

    # إعدادات اللغة في الجانبي
    if "lang" not in st.session_state:
        st.session_state["lang"] = get_setting("lang") or "ar"

    current_lang = st.session_state.get("lang", "en")

    if st.sidebar.button(f"🌐 Change Language ({'AR' if current_lang == 'en' else 'EN'})"):
        new_lang = "ar" if current_lang == "en" else "en"
        set_setting("lang", new_lang)
        st.session_state["lang"] = new_lang
        st.rerun()
    # 1. القاموس المرجعي لكل القوائم (المفاتيح والأسماء)
    all_menu_map = {
        "inventory": t("📦 Inventory", "📦 المخزن"),
        "issue_invoice": t("🧾 Issue Invoice", "🧾 صرف فاتورة"),
        "invoice_mgmt": t("📄 Invoice Management", "📄 إدارة الفواتير"),
        "reports": t("📊 Reports", "📊 التقارير"),
        "import_export": t("📁 Import/Export Excel", "📁 استيراد/تصدير"),
        "stock_audit": t("📋 Stock Audit", "📋 جرد المخزون"),
        "supplier_receipts": t("📂 Supplier Receipts", "📂 سندات الموردين"),
        "equipment_custody": t("📂 equipment_custody", "📂العهد"),
        "settings": t("⚙️ Settings & Users", "⚙️ الإعدادات")
    }

    # 2. جلب المفاتيح المسموحة للمستخدم الحالي
    current_user = st.session_state.get('username')
    user_role = st.session_state.get('user_role')

    if user_role == 'admin':
        # المسؤول يرى كل القوائم تلقائياً
        user_allowed_keys = list(all_menu_map.keys())
    else:
        # المستخدم العادي يرى فقط ما حددته له في الإعدادات
        user_allowed_keys = get_user_menu_perms(current_user)

    # 3. بناء القائمة المصفاة بناءً على الصلاحيات
    menu_options = []
    for key in user_allowed_keys:
        if key in all_menu_map:
            menu_options.append({"key": key, "label": all_menu_map[key]})

    # 4. عرض القائمة الجانبية (Sidebar)
    if menu_options:
        menu_labels = [opt["label"] for opt in menu_options]
        menu_choice = st.sidebar.radio(t("Go to:", "انتقل إلى:"), menu_labels)
        
        # ربط الاختيار بالمفتاح التشغيلي (menu_key)
        menu_key = next(opt["key"] for opt in menu_options if opt["label"] == menu_choice)
    else:
        st.sidebar.warning(t("No Permissions Assigned", "لم يتم تعيين صلاحيات وصول لك"))
        menu_key = None



         # ======================================
    if menu_key == "inventory":
        # تصفير بيانات الفاتورة فور الدخول للمخزون
        st.session_state['last_pdf'] = None
        st.session_state['last_inv_no'] = None

        st.header(t("📦 Inventory Management", "📦 إدارة المخزون"))
        current_user = st.session_state.get("username")

            # 1️⃣ جلب وتحديد كافة المشاريع بشكل موحد لجميع المستخدمين
        # ==========================================================
        projects = get_projects_list()
        
        # قائمة اختيار المشروع تظهر للجميع الآن دون استثناءات
        selected_project = st.selectbox(
            t("Select Project", "اختر المشروع"), 
            projects, 
            key="inv_main_sel"
        )

        # 2️⃣ إنشاء التبويبات الثلاثة بشكل موحد لجميع المستخدمين
        # ==========================================================
        tabs = st.tabs([
            t("View Inventory", "عرض المخزون"), 
            t("Add / Edit Item", "إضافة / تعديل صنف"), 
            t("Transfer Items", "نقل مواد")
        ])

        # 🟢 التبويب الأول: عرض المخزون
        # ======================================
        with tabs[0]:
            # خيارات طريقة العرض تظهر للجميع
            view_option = st.radio(
                t("View Mode", "طريقة العرض"), 
                [t("Full Inventory", "كامل المخزون"), t("By Project", "حسب المشروع")], 
                horizontal=True, 
                key="v_mode_secure"
            )

            if view_option == t("Full Inventory", "كامل المخزون"):
                query = "SELECT * FROM inventory ORDER BY item ASC"
                df = pd.read_sql(query, engine)
            else:
                # تصفية مرنة بناءً على المشروع المختار في القائمة المنسدلة للجميع
                target_q = selected_project
                query = "SELECT * FROM inventory WHERE (project_name=%s OR project=%s) ORDER BY item ASC"
                df = pd.read_sql(query, engine, params=(target_q, target_q))

            if 'main_qty' in df.columns:
                df = df.drop(columns=['main_qty'])

            search_q = st.text_input(t("Quick Search", "بحث سريع"), key="search_inv_main")
            if search_q and not df.empty:
                df = df[df['item'].astype(str).str.contains(search_q, case=False, na=False) | 
                        df['code'].astype(str).str.contains(search_q, case=False, na=False)]

            if not df.empty:
                st.dataframe(df, width="stretch")
            else:
                st.info(t("No items found", "لا توجد أصناف لهذا المشروع حالياً"))

        # 🔵 التبويب الثاني: إضافة / تعديل صنف
        # ======================================
        with tabs[1]:
            st.subheader(t("Add or Edit Items", "إضافة أو تعديل الأصناف"))
            
            current_user = st.session_state.get('username', 'Admin')
            target_p = selected_project

            if "receipt_cart" not in st.session_state:
                st.session_state["receipt_cart"] = []

            if "receipt_pdf" not in st.session_state:
                st.session_state["receipt_pdf"] = None

            # 🔹 تعريف كافة المدخلات الأساسية في الأعلى لضمان قراءتها في كل البلوكات
            code = st.text_input(t("Item Code", "كود الصنف"), key="input_code")
            name = st.text_input(t("Item Name", "اسم الصنف"), key="input_name")
            supplier = st.text_input(t("Supplier", "المورد"), key="input_supp")

            col1, col2 = st.columns(2)
            with col1:
                qty = st.number_input(t("Quantity", "الكمية"), min_value=0.0, step=1.0, key="input_qty")
            with col2:
                price = st.number_input(t("Price", "السعر"), min_value=0.0, step=1.0, key="input_price")

            unit = st.text_input(t("Unit", "الوحدة"), key="input_unit")

            # ======================================
            # ➕ إضافة للسلة (سند الاستلام)
            # ======================================
            if st.button(t("➕ Add To Receipt", "➕ إضافة لسند الاستلام"), use_container_width=True, key="btn_add_receipt"):
                if not code or not name or qty <= 0:
                    st.error(t("Code, Name and Quantity required", "يجب إدخال الكود والاسم والكمية"))
                else:
                    st.session_state["receipt_cart"].append({
                        "code": code,
                        "item": name,
                        "qty": qty,
                        "unit": unit,
                        "price": price,
                        "supplier": supplier,
                        "project": target_p
                    })
                    st.success(t("Added to receipt", "تمت الإضافة إلى سند الاستلام"))
                    st.rerun()

            # ======================================
            # 📋 عرض السلة والـ Save الخاص بها
            # ======================================
            if st.session_state["receipt_cart"]:
                st.markdown("### 📋 سند الاستلام")
                receipt_df = pd.DataFrame(st.session_state["receipt_cart"])
                st.dataframe(receipt_df, use_container_width=True)

                col_r1, col_r2 = st.columns(2)
                with col_r1:
                    if st.button(t("🗑 Clear Receipt", "🗑 مسح السند"), use_container_width=True, key="btn_clear_receipt"):
                        st.session_state["receipt_cart"] = []
                        st.rerun()

                with col_r2:
                    if st.button(t("🖨 Save & Print Receipt", "🖨 حفظ وطباعة السند"), use_container_width=True, key="btn_save_receipt_main"):
                        try:
                            conn = get_db_connection()
                            cursor = conn.cursor()
                            doc_no = f"REC-{datetime.now().strftime('%Y%m%d%H%M%S')}"

                            for row in st.session_state["receipt_cart"]:
                                cursor.execute("""
                                    SELECT id FROM inventory 
                                    WHERE code=%s AND (project_name=%s OR project=%s)
                                """, (row["code"], target_p, target_p))
                                exists = cursor.fetchone()

                                if exists:
                                    cursor.execute("""
                                        UPDATE inventory 
                                        SET qty = qty + %s, price = %s, supplier = %s
                                        WHERE code=%s AND (project_name=%s OR project=%s)
                                    """, (row["qty"], row["price"], row["supplier"], row["code"], target_p, target_p))
                                else:
                                    cursor.execute("""
                                        INSERT INTO inventory (code, item, qty, unit, price, supplier, project, project_name)
                                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                                    """, (row["code"], row["item"], row["qty"], row["unit"], row["price"], row["supplier"], target_p, target_p))

                                # تسجيل الحركة في جدول الحركات للتقارير مع اسم المستخدم
                                cursor.execute("""
                                    INSERT INTO transactions (date, doc_no, type, code, item, qty, price, project, user)
                                    VALUES (NOW(), %s, 'IN', %s, %s, %s, %s, %s, %s)
                                """, (doc_no, row["code"], row["item"], row["qty"], row["price"], target_p, current_user))

                            conn.commit()
                            conn.close()

                            # توليد الـ PDF
                            pdf_buffer = generate_issue_pdf_web(
                                recipient="المستودع",
                                project=target_p,
                                doc_no=doc_no,
                                title="سند استلام مواد",
                                cart_items_list=st.session_state["receipt_cart"]
                            )
                            st.session_state["receipt_pdf"] = pdf_buffer.getvalue()
                            st.session_state["receipt_cart"] = []
                            st.success(t("Receipt saved successfully", "تم حفظ المواد وإنشاء سند الاستلام وتحديث التقارير!"))
                            st.rerun()
                        except Exception as e:
                            st.error(f"Error: {e}")

            # زر تحميل الـ PDF
            if st.session_state.get("receipt_pdf"):
                st.download_button(
                    "📥 تحميل سند الاستلام PDF",
                    data=st.session_state["receipt_pdf"],
                    file_name="Receipt_IN.pdf",
                    mime="application/pdf",
                    use_container_width=True,
                    key="btn_download_receipt_pdf"
                )

            st.markdown("---") # خط فاصل للتنظيم

            # =========================================================
            # 💾 أزرار الحفظ الفردي والحذف الفردي (منظمة داخل تبويبها)
            # =========================================================
            col_add, col_delete = st.columns(2)
            with col_add:
                if st.button(t("💾 Save Item", "💾 حفظ الصنف"), use_container_width=True, key="btn_save_item"):
                    if not code or not name:
                        st.error(t("Code and Name required", "الكود والاسم مطلوبان"))
                    else:
                        conn = get_db_connection()
                        cursor = conn.cursor()
                        cursor.execute("SELECT id FROM inventory WHERE code=%s AND (project_name=%s OR project=%s)", (code, target_p, target_p))
                        exists = cursor.fetchone()

                        doc_no_manual = f"MAN-{datetime.now().strftime('%Y%m%d%H%M%S')}"

                        if exists:
                            cursor.execute("""
                                UPDATE inventory SET item=%s, supplier=%s, qty=qty+%s, price=%s, unit=%s, project=%s, project_name=%s
                                WHERE code=%s AND (project_name=%s OR project=%s)
                            """, (name, supplier, qty, price, unit, target_p, target_p, code, target_p, target_p))
                            st.success(t("Item updated", "تم تحديث الصنف بنجاح"))
                        else:
                            cursor.execute("""
                                INSERT INTO inventory (code, item, supplier, qty, price, unit, project, project_name)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            """, (code, name, supplier, qty, price, unit, target_p, target_p))
                            st.success(t("Item added", "تمت إضافة الصنف بنجاح"))

                        # تسجيل حركة الإضافة اليدوية الفردية في التقارير مع اسم المستخدم
                        cursor.execute("""
                            INSERT INTO transactions (date, doc_no, type, code, item, qty, price, project, user)
                            VALUES (NOW(), %s, 'IN', %s, %s, %s, %s, %s, %s)
                        """, (doc_no_manual, code, name, qty, price, target_p, current_user))

                        conn.commit()
                        conn.close()
                        st.rerun()

            with col_delete:
                if current_user != "zizo":
                    if st.button(t("🗑 Delete Item", "🗑 حذف الصنف"), use_container_width=True, key="btn_delete_main"):
                        if not code:
                            st.warning(t("Enter code first", "ادخل الكود أولاً"))
                        else:
                            conn = get_db_connection()
                            cursor = conn.cursor()
                            cursor.execute("DELETE FROM inventory WHERE code=%s AND (project_name=%s OR project=%s)", (code, selected_project, selected_project))
                            conn.commit()
                            conn.close()
                            st.success(t("Item deleted", "تم حذف الصنف من المخزن"))
                            st.rerun()


                           
        if current_user != "zizo" and len(tabs) > 2:
            with tabs[2]:
                st.subheader(t("🔄 Transfer Between Projects", "🔄 نقل مواد بين المشاريع"))

                col_from, col_to = st.columns(2)
                with col_from:
                    # إضافة خيار "كامل المخزون" يسمح لك بسحب مواد من أي مكان وتوجيهها لمشروع محدد
                    from_project = st.selectbox(t("From Project", "من مشروع"), [t("Full Inventory", "كامل المخزون")] + projects, key="t_from_sel")
                with col_to:
                    to_project = st.selectbox(t("To Project", "إلى مشروع"), projects, key="t_to_sel")

                if from_project == to_project:
                    st.warning(t("Cannot transfer to same project", "لا يمكن النقل لنفس المشروع"))
                else:
                    search_t = st.text_input(t("Search Item", "بحث عن صنف (اسم أو كود)"), key="s_trans_item")
                    
                    conn = get_db_connection()
                    cursor = conn.cursor()
                    
                    # جلب البيانات مع التأكد من جلب اسم المشروع الحالي للصنف
                    if from_project == t("Full Inventory", "كامل المخزون"):
                        cursor.execute("SELECT code, item, qty, price, unit, supplier, project, project_name FROM inventory WHERE qty > 0")
                    else:
                        cursor.execute("SELECT code, item, qty, price, unit, supplier, project, project_name FROM inventory WHERE (project=%s OR project_name=%s) AND qty > 0", (from_project, from_project))
                    
                    all_items = cursor.fetchall()
                    conn.close()

                    # تحسين الفلترة لتشمل الكود والاسم
                    filtered = [i for i in all_items if search_t.lower() in str(i[1]).lower() or search_t.lower() in str(i[0]).lower()] if search_t else all_items
                    
                    if filtered:
                        # عرض اسم المشروع الأصلي للصنف بجانب اسمه (مفيد جداً في حالة "كامل المخزون")
                        item_d = {f"{i[1]} ({i[0]}) | Source: {i[6] or i[7]}": i for i in filtered}
                        sel_label = st.selectbox(t("Select Item", "اختر الصنف"), list(item_d.keys()), key="t_sel")
                        i_data = item_d[sel_label]
                        
                        # تحديد المشروع المصدر الفعلي للصنف المختير
                        actual_source = i_data[6] if i_data[6] else i_data[7]

                        t_qty_input = st.number_input(t("Qty", "الكمية"), min_value=0.1, max_value=float(i_data[2]), value=min(1.0, float(i_data[2])))
                        
                        if st.button(t("🚚 Transfer", "🚚 تنفيذ النقل"), width="stretch", type="primary"):
                            conn = get_db_connection()
                            cursor = conn.cursor()
                            try:
                                # 1. الخصم من المصدر الفعلي (باستخدام الكود والمشروع بدقة)
                                cursor.execute("UPDATE inventory SET qty = qty - %s WHERE code=%s AND (project=%s OR project_name=%s)", 
                                             (t_qty_input, i_data[0], actual_source, actual_source))
                                
                                # 2. الإضافة للمستهدف (تحديث الحقلين معاً لضمان الظهور في التقارير)
                                cursor.execute("SELECT id FROM inventory WHERE code=%s AND (project=%s OR project_name=%s)", 
                                             (i_data[0], to_project, to_project))
                                
                                target_record = cursor.fetchone()
                                if target_record:
                                    cursor.execute("UPDATE inventory SET qty = qty + %s WHERE id=%s", (t_qty_input, target_record[0]))
                                else:
                                    cursor.execute("""
                                        INSERT INTO inventory (code, item, qty, price, unit, supplier, project, project_name) 
                                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                                    """, (i_data[0], i_data[1], t_qty_input, i_data[3], i_data[4], i_data[5], to_project, to_project))
                                
                                conn.commit()
                                st.success(t(f"Successfully transferred {t_qty_input} to {to_project}", f"تم نقل {t_qty_input} بنجاح إلى {to_project}"))
                                st.rerun()
                            except Exception as e:
                                conn.rollback()
                                st.error(f"Error: {e}")
                            finally:
                                conn.close()
                    else:
                        st.info(t("No items matching your search", "لا توجد أصناف تطابق بحثك"))
        # أضف تبويب "جرد المشاريع" في قائمة التبويبات لديك
        # tabs = st.tabs([..., t("Project Summary", "جرد المشاريع")])

        with tabs[-1]: # التبويب الأخير (الجرد)
            st.subheader(t("📊 Inventory Summary by Project", "📊 ملخص المخزون حسب المشروع"))
            
            # استعلام لجلب إجمالي الكميات والقيم المالية لكل مشروع
            summary_query = """
                SELECT 
                    COALESCE(project_name, project) as project_label,
                    COUNT(id) as total_items,
                    SUM(qty) as total_qty,
                    SUM(qty * price) as total_value
                FROM inventory
                GROUP BY project_label
                ORDER BY total_value DESC
            """
            
            try:
                df_summary = pd.read_sql(summary_query, engine)
                
                if not df_summary.empty:
                    # تحسين مظهر الجدول للعرض
                    df_summary.columns = [
                        t("Project Name", "اسم المشروع"),
                        t("Items Count", "عدد الأصناف"),
                        t("Total Qty", "إجمالي الكمية"),
                        t("Inventory Value", "قيمة المخزون (ريال)")
                    ]
                    
                    # عرض بطاقات سريعة (Metrics) لأعلى القيم
                    total_all_value = df_summary[t("Inventory Value", "قيمة المخزون (ريال)")].sum()
                    st.metric(t("Total Global Inventory Value", "إجمالي قيمة مخزون الشركة"), f"{total_all_value:,.2f} SR")
                    
                    st.dataframe(df_summary, width="stretch", hide_index=True)
                    
                    # رسم بياني بسيط لتوزيع القيمة بين المشاريع
                    st.bar_chart(data=df_summary, x=t("Project Name", "اسم المشروع"), y=t("Inventory Value", "قيمة المخزون (ريال)"))
                    
                else:
                    st.info(t("No data available for summary.", "لا توجد بيانات متاحة للملخص."))
            except Exception as e:
                st.error(f"Error generating summary: {e}")



        # 🔴 التبويب الثالث: نقل مواد (للأدمن فقط)
        # ======================================
    elif menu_key == "issue_invoice":
        if 'cart_items' not in st.session_state:
            st.session_state['cart_items'] = []

        st.header(t("🧾 Create Material Issue Invoice", "🧾 إنشاء فاتورة صرف مواد"))

        col_inv1, col_inv2 = st.columns(2)
        with col_inv1:
            recipient = st.text_input(t("Recipient Name", "اسم المستلم"), key="inv_recipient")
        with col_inv2:
            projects_list = get_projects_list()
            project_name = st.selectbox(t("Project Name", "اسم المشروع"), projects_list, key="inv_project_select")
        
        # ==============================
        # الخيار الأول: البحث السريع اليدوي
        # ==============================
        search_q = st.text_input(t("Quick search...", "بحث سريع عن مادة بالكود أو الاسم..."), key="inv_quick_search")
        
        if search_q:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            
            query = """
                SELECT * FROM inventory 
                WHERE (item LIKE %s OR code LIKE %s)
            """
            cursor.execute(query, (f'%{search_q}%', f'%{search_q}%'))
            search_results = cursor.fetchall()
            conn.close()

            if search_results:
                for r in search_results:
                    c_btn, c_qty, c_info = st.columns(3)
                    item_proj = (r.get('project_name') or r.get('project') or "").strip()
                    
                    unique_key = f"{r['code']}_{r['id']}"
                    max_available = float(r.get('qty', 0))
                    
                    # معالجة ذكية ومتقدمة لتطابق أسماء المشاريع لتفادي ترتيب الكلمات والرموز
                    proj_sel_clean = project_name.lower().replace("-", " ").split() if project_name else []
                    item_proj_clean = item_proj.lower().replace("-", " ")
                    
                    is_project_match = any(word in item_proj_clean for word in proj_sel_clean if len(word) > 2)
                    is_main_warehouse = "main" in item_proj_clean or "رئيسي" in item_proj_clean
                    
                    is_allowed = is_project_match or is_main_warehouse
                    is_disabled = (max_available <= 0) or (not is_allowed)
                    
                    with c_qty:
                        if max_available <= 0:
                            q_val = st.number_input(t("Qty", "الكمية"), min_value=0.0, max_value=0.0, value=0.0, disabled=True, key=f"q_{unique_key}")
                        else:
                            q_val = st.number_input(t("Qty", "الكمية"), min_value=0.0, max_value=max_available, value=min(1.0, max_available), disabled=not is_allowed, key=f"q_{unique_key}")
                    
                    with c_btn:
                        st.markdown('<div style="margin-top: 25px;"></div>', unsafe_allow_html=True)
                        if st.button(t("➕ Add", "➕ إضافة"), key=f"add_{unique_key}", use_container_width=True, disabled=is_disabled):
                            st.session_state['cart_items'].append({
                                'code': r['code'], 'item': r['item'], 'project': item_proj,
                                'qty': q_val, 'unit': r['unit'], 'price': r['price'], 'supplier': r['supplier']
                            })
                            st.rerun()

                    with c_info:
                        if is_project_match:
                            source_color = "green"  
                        elif is_main_warehouse:
                            source_color = "blue"   
                        else:
                            source_color = "red"    
                            
                        st.markdown(
                            f"**{r['item']}** | {r['code']}  \n"
                            f"{t('Available Stock', 'المخزون المتاح')}: **{max_available} {r['unit']}** | "
                            f":{source_color}[{item_proj}]"
                        )

        # ==============================
        # الخيار الثاني: نظام استيراد الفاتورة عبر إكسل
        # ==============================
        st.markdown("---")
        st.subheader(t("📊 Import via Excel", "📊 استيراد الفاتورة عبر إكسل"))
        
        uploaded_file = st.file_uploader(
            t("Upload Excel file (.xlsx) with 'code' and 'qty'", "ارفع ملف إكسل (.xlsx) يحتوي على 'code' و 'qty'"), 
            type=["xlsx"],
            key="excel_invoice_import"
        )

        if uploaded_file:
            import pandas as pd
            try:
                df = pd.read_excel(uploaded_file)
                
                if 'code' not in df.columns or 'qty' not in df.columns:
                    st.error(t("Excel must contain columns named 'code' and 'qty'", "يجب أن يحتوي ملف الإكسل على أعمدة بأسماء 'code' و 'qty'"))
                else:
                    if st.button(t("🚀 Process Excel & Add to Cart", "🚀 معالجة ملف الإكسل وإضافة المواد للسلة"), key="process_excel_btn"):
                        if not project_name:
                            st.warning(t("Please select a project first", "الرجاء اختيار المشروع أولاً قبل رفع الملف"))
                        else:
                            conn = get_db_connection()
                            cursor = conn.cursor(dictionary=True)
                            
                            success_count = 0
                            error_logs = []

                            for index, row in df.iterrows():
                                excel_code = str(row['code']).strip()
                                try:
                                    excel_qty = float(row['qty'])
                                except:
                                    excel_qty = 0.0
                                
                                line_no = index + 2
                                
                                if excel_qty <= 0:
                                    error_logs.append(f"السطر {line_no}: الكمية المطلوبة ({excel_qty}) غير صالحة.")
                                    continue

                                query = "SELECT * FROM inventory WHERE code = %s"
                                cursor.execute(query, (excel_code,))
                                db_items = cursor.fetchall()

                                if not db_items:
                                    error_logs.append(f"السطر {line_no}: الكود '{excel_code}' غير موجود نهائياً بالمخزن.")
                                    continue
                                
                                r = db_items[0]
                                max_available = float(r.get('qty', 0))
                                item_proj = (r.get('project_name') or r.get('project') or "").strip()

                                # تطبيق المنطق الذكي على الإكسل لتجنب أخطاء كتابة المشاريع
                                proj_sel_clean = project_name.lower().replace("-", " ").split()
                                item_proj_clean = item_proj.lower().replace("-", " ")
                                
                                is_project_match = any(word in item_proj_clean for word in proj_sel_clean if len(word) > 2)
                                is_main_warehouse = "main" in item_proj_clean or "رئيسي" in item_proj_clean
                                
                                if not (is_project_match or is_main_warehouse):
                                    error_logs.append(f"السطر {line_no}: المادة تتبع لمشروع '{item_proj}' ولا يمكن صرفها للمشروع المختار.")
                                    continue

                                if excel_qty > max_available:
                                    error_logs.append(f"السطر {line_no}: المادة '{r['item']}' كميتها المطلوبة ({excel_qty}) أكبر من المتاح ({max_available}).")
                                    continue

                                # 💡 تم إصلاح وإغلاق الحقل المنقطع هنا
                                st.session_state['cart_items'].append({
                                    'code': r['code'], 
                                    'item': r['item'], 
                                    'project': item_proj,
                                    'qty': excel_qty, 
                                    'unit': r['unit'], 
                                    'price': r['price'], 
                                    'supplier': r.get('supplier', '')
                                })
                                success_count += 1
                            
                            conn.close()
                            
                            # عرض النتائج والأخطاء إن وجدت
                            if success_count > 0:
                                st.success(t(f"Successfully added {success_count} items to cart!", f"✅ تم إضافة {success_count} بند إلى السلة بنجاح!"))
                            if error_logs:
                                with st.expander(t("View Import Warnings", "عرض تنبيهات وأخطاء الاستيراد")):
                                    for log in error_logs:
                                        st.warning(log)
                            st.rerun()
            except Exception as excel_err:
                st.error(f"خطأ أثناء قراءة ملف الإكسل: {excel_err}")
        # --- 🌐 تقسيم الصفحة لتبويبين: السلة الحالية والمرتجعات ---
        tab_cart, tab_return = st.tabs([t("🛒 Current Cart", "🛒 السلة الحالية"), t("↩️ Return Invoice", "↩️ مرتجع فواتير الصرف")])

        # =========================================================
        # 🛒 التبويب الأول: السلة وعملية الحفظ الأصلية
        # =========================================================
        with tab_cart:
            if st.session_state['cart_items']:
                st.subheader(t("🛒 Selected Items", "🛒 المواد المختارة في السلة"))
                
                for i, item in enumerate(st.session_state['cart_items']):
                    c1, c2, c3, c4 = st.columns([3, 1, 1, 0.5])
                    with c1:
                        st.write(f"**{item['item']}** ({item['code']})")
                    with c2:
                        st.write(f"{t('Qty', 'الكمية')}: {item['qty']}")
                    with c3:
                        st.write(f"{item['price']} {t('SAR', 'ريال')}")
                    with c4:
                        if st.button("❌", key=f"del_{i}"):
                            st.session_state['cart_items'].pop(i)
                            st.rerun()
                
                st.divider()
                
                # --- 🔘 أزرار التحكم ---
                col_clear, col_save = st.columns(2)

                with col_clear:
                    if st.button(t("🗑 Clear Cart", "🗑 تفريغ السلة"), key="clear_cart_btn", use_container_width=True):
                        st.session_state['cart_items'] = []
                        st.rerun()

                with col_save:
                    if st.button(t("✅ Save & Print", "✅ حفظ وطباعة"), type="primary", key="save_invoice_btn", use_container_width=True):
                        if not recipient:
                            st.error(t("Recipient required", "اسم المستلم مطلوب"))
                        elif not project_name:
                            st.error(t("Project required", "المشروع مطلوب"))
                        else:
                            last_val = get_setting("last_inv")
                            new_no = int(last_val if last_val and str(last_val).isdigit() else 0) + 1
                            formatted_inv_no = f"{new_no:04d}"

                            if save_invoice_web(recipient, project_name, st.session_state['cart_items']):
                                set_setting("last_inv", str(new_no))
                                pdf_buffer = generate_issue_pdf_web(recipient, project_name, formatted_inv_no, t("Issue Note", "سند صرف"), st.session_state['cart_items'])
                                
                                if pdf_buffer:
                                    st.session_state['last_pdf'] = pdf_buffer.getvalue()
                                    st.session_state['last_inv_no'] = formatted_inv_no
                                    st.success(f"✅ تم الحفظ برقم: {formatted_inv_no}")
                                    st.rerun()
            else:
                st.info(t("Cart is empty. Search and add items above.", "السلة فارغة. ابحث وأضف مواد أعلاه."))

            # --- 📄 قسم تحميل الملف بعد الحفظ بنجاح ---
            if st.session_state.get("last_pdf"):
                st.write("---")
                st.download_button(
                    label=t("📥 Download PDF Now", "📥 تحميل الفاتورة الآن"),
                    data=st.session_state["last_pdf"],
                    file_name=f"Invoice_{st.session_state.get('last_inv_no','0001')}.pdf",
                    mime="application/pdf",
                    key="download_pdf_btn",
                    use_container_width=True
                )

                if st.button(t("🆕 New Invoice", "🆕 فاتورة جديدة"), key="new_inv_btn", use_container_width=True):
                    st.session_state['cart_items'] = []
                    st.session_state['last_pdf'] = None
                    st.rerun()

        # =========================================================
        # ↩️ التبويب الثاني: النظام المحاسبي لإرجاع فواتير الصرف (المرتجع)
        # =========================================================
        with tab_return:
            st.subheader(t("↩️ Process Material Return", "↩️ معالجة مرتجع صرف المواد"))
            
            # حقل إدخال رقم مستند الصادر للمراجعة
            return_doc_no = st.text_input(t("Enter Invoice / Document Number to Return", "أدخل رقم الفاتورة أو المستند المراد إرجاعه للمستودع"), key="return_doc_input")
            
            if return_doc_no:
                # جلب بنود الفاتورة المدخلة للتأكد من صحتها وعرضها قبل المرتجع
                conn = get_db_connection()
                cursor = conn.cursor(dictionary=True)
                cursor.execute("SELECT * FROM transactions WHERE doc_no=%s AND type='OUT'", (return_doc_no,))
                invoice_items = cursor.fetchall()
                conn.close()
                
                if invoice_items:
                    st.info(f"📋 تم العثور على {len(invoice_items)} بند تابع للمستند رقم {return_doc_no}")
                    
                    # تحويل البيانات لجدول للعرض المعاين
                    df_return_preview = pd.DataFrame(invoice_items)
                    df_return_preview = df_return_preview.rename(columns={
                        'item': 'المادة', 'code': 'الكود', 'qty': 'الكمية المصرومة', 'project': 'المشروع', 'person': 'المستلم'
                    })
                    st.dataframe(df_return_preview[['المادة', 'الكود', 'الكمية المصرومة', 'المشروع', 'المستلم']], use_container_width=True)
                    
                    # زر تنفيذ عملية المرتجع الرسمي
                    if st.button(t("Confirm Return Items to Stock", "🔄 تأكيد إرجاع المواد وعكس القيد بالمخزن"), type="primary", use_container_width=True, key="confirm_return_btn"):
                        try:
                            conn = get_db_connection()
                            cursor = conn.cursor()
                            
                            for row in invoice_items:
                                # 1. إعادة إرجاع الكمية المصرومة وإضافتها مجدداً للمخزن (تحديث المخزون المتاح)
                                cursor.execute(
                                    "UPDATE inventory SET qty = qty + %s WHERE code=%s AND project=%s",
                                    (row['qty'], row['code'], row['project'])
                                )
                                
                                # 2. تسجيل حركة مرتجع رسمية في جدول الحركات (حركة IN من نوع مرتجع مستودعي لتوثيق المستند)
                                cursor.execute("""
                                    INSERT INTO transactions
                                    (date, doc_no, code, item, qty, price, project, supplier, type)
                                    VALUES
                                    (NOW(), %s, %s, %s, %s, %s, %s, %s, 'IN')
                                """, (
                                    f"RET-{return_doc_no}",
                                    row['code'],
                                    row['item'],
                                    row['qty'],
                                    row['price'],
                                    row['project'],
                                    f"مرتجع من {row['person']}"
                                ))
                                
                                # 3. تعديل أو إلغاء المستند الصادر الأصلي لمنع تكرار إرجاعه
                                cursor.execute("DELETE FROM transactions WHERE id=%s", (row['id'],))
                                
                            conn.commit()
                            conn.close()
                            
                            st.success(t(f"Invoice {return_doc_no} reversed successfully! All quantities returned to stock.", f"✅ تم معالجة المرتجع للمستند {return_doc_no} بنجاح، وأُعيدت كافة المواد للمخزن."))
                            import time
                            time.sleep(1.5)
                            st.rerun()
                            
                        except Exception as return_err:
                            st.error(f"خطأ أثناء تنفيذ المرتجع: {return_err}")
                else:
                    st.warning(t("No outgoing invoice found with this number.", "لم يتم العثور على أي فاتورة صرف تحمل هذا الرقم في النظام."))
    elif menu_key == "invoice_mgmt":
        st.header(t("📄 Invoice Management", "📄 إدارة الفواتير"))
        
        current_user = st.session_state.get("username", None)
        if not current_user:
            st.warning(t("Please log in to access invoices", "الرجاء تسجيل الدخول للوصول إلى الفواتير"))
            st.stop()
            
        if "last_invoice_search" not in st.session_state:
            st.session_state["last_invoice_search"] = []
            
        st.subheader(t("🔎 Search & Print Invoice", "🔎 البحث وطباعة الفاتورة برقم السند"))
        search_doc = st.text_input(t("Enter Invoice No", "ادخل رقم السند / الفاتورة"))
        
        if st.button(t("Search", "بحث")):
            if not search_doc.strip().isdigit():
                st.error(t("Invoice must be numeric", "رقم السند يجب أن يكون رقماً"))
            else:
                conn = get_db_connection()
                if conn:
                    c = conn.cursor(dictionary=True)
                    try:
                        c.execute("SELECT * FROM transactions WHERE doc_no = %s ORDER BY id ASC", (int(search_doc),))
                        results = c.fetchall()
                        st.session_state["last_invoice_search"] = results
                    finally:
                        c.close()
                        conn.close()

        results = st.session_state.get("last_invoice_search", [])
        
        if results:
            df_res = pd.DataFrame(results)
            st.dataframe(df_res, use_container_width=True)
            
            first_row = results[0]
            
            raw_doc = str(first_row.get('doc_no', ''))
            formatted_doc_no = raw_doc.zfill(4) if raw_doc.isdigit() else raw_doc
            
            recipient_val = str(first_row.get('person') or first_row.get('supplier') or '')
            project_val = str(first_row.get('project') or '')
            
            is_in = first_row.get('type') == 'IN'
            pdf_title = "Receipt Note" if is_in else "Issue Note"
            
            cart_items_for_pdf = []
            for r in results:
                cart_items_for_pdf.append({
                    'code': r.get('code', ''),
                    'item': r.get('item', ''),
                    'unit': r.get('unit', ''),
                    'qty': r.get('qty', 0),
                    'project': r.get('project', project_val)
                })
                
            pdf_buffer = generate_issue_pdf_web(
                recipient=recipient_val,
                project=project_val,
                doc_no=formatted_doc_no,
                title=pdf_title,
                cart_items_list=cart_items_for_pdf
            )
            
            st.divider()
            if pdf_buffer:
                pdf_bytes = pdf_buffer.getvalue() if hasattr(pdf_buffer, 'getvalue') else pdf_buffer
                
                st.download_button(
                    label=t(f"📥 Download PDF Invoice ({formatted_doc_no})", f"📥 تحميل الفاتورة بصيغة PDF ({formatted_doc_no})"),
                    data=pdf_bytes,
                    file_name=f"{pdf_title.replace(' ', '_')}_{formatted_doc_no}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True
                )
                
                import base64
                base64_pdf = base64.b64encode(pdf_bytes).decode('utf-8')
                pdf_display = f'<iframe src="data:application/pdf;base64,{base64_pdf}" width="100%" height="800" type="application/pdf"></iframe>'
                with st.expander(t("👁️ Preview PDF Invoice", "👁️ معاينة الفاتورة هنا"), expanded=True):
                    st.markdown(pdf_display, unsafe_allow_html=True)
            else:
                st.error(t("Failed to generate PDF.", "حدث خطأ أثناء توليد ملف الـ PDF."))

        elif search_doc and search_doc.strip().isdigit():
            st.info(t("No records found for this invoice.", "لا توجد سجلات لهذا الرقم."))

        st.divider()
        st.subheader(t("⚙️ System Settings", "⚙️ إعدادات النظام"))
        if st.session_state.get('user_role') == 'admin':
            with st.expander(t("⚠️ Danger Zone: Reset Invoice Counter", "⚠️ منطقة العمليات الحساسة: إعادة ضبط عداد الفواتير")):
                if st.button(t("🔄 Reset Invoice Counter to 01", "🔄 إعادة ضبط الترقيم إلى 01"), type="secondary"):
                    set_setting("last_inv", "0")
                    st.warning(t("Counter reset to 0. Next invoice will be 01.", "تم تصفير العداد إلى 0. الفاتورة القادمة ستكون رقم 01."))
                    st.rerun()
        else:
            st.info(t("Settings options are for admins only.", "خيارات الإعدادات مخصصة للمسؤولين فقط."))
    # =========================================================
    # ⚠️ تأكد من وجود هذا الجزء قبل السطر 2065 مباشرة
    # =========================================================
    elif menu_key == "reports":
        st.header(t("📊 Reports & Analytics", "📊 التقارير والتحليلات"))
        
        user_projects = get_user_projects(st.session_state['username'])
        project_options = [t("All Projects", "كل المشاريع")] + user_projects
        selected_project = st.selectbox(t("Filter by Project", "تصفية حسب المشروع"), project_options)
        
        report_type = st.selectbox(
            t("Select Report Type", "اختر نوع التقرير"),
            [
                t("Incoming Logistics (IN)", "تقرير الوارد (إضافات المخزن)"),
                t("Outgoing Transactions (OUT)", "تقرير الصادر (حركات الصرف)")
            ]
        )
        st.divider()

        if selected_project == t("All Projects", "كل المشاريع"):
            project_filter = ""
            params = ()
        else:
            simple_name = selected_project.split(' ')[0].strip()
            project_filter = "AND project LIKE %s"
            params = (f"%{simple_name}%",)
             
     # =========================================================
   # 📥 1. تقرير الوارد (إضافات المخزن)
        # =========================================================
        if report_type == t("Incoming Logistics (IN)", "تقرير الوارد (إضافات المخزن)"):
            st.subheader(f"📥 {report_type} - {selected_project}")
            
            query = f"""
                SELECT date as 'التاريخ', doc_no as 'رقم المستند', code as 'الكود', 
                       item as 'المادة', qty as 'الكمية', price as 'السعر', 
                       project as 'المشروع', supplier as 'المورد'
                FROM transactions 
                WHERE type='IN' {project_filter} 
                ORDER BY date DESC
            """
            
            try:
                df_in = pd.read_sql(query, engine, params=params)
                
                if not df_in.empty:
                    st.dataframe(df_in, use_container_width=True)
                    
                    # 🟢 تصدير إلى Excel باستخدام التوافقية السحابية المدمجة
                    buffer_excel = io.BytesIO()
                    with pd.ExcelWriter(buffer_excel, engine='xlsxwriter') as writer:
                        df_in.to_excel(writer, sheet_name='Incoming_Report', index=False)
                    
                    st.download_button(
                        label="📥 تصدير تقرير الوارد الحالي إلى Excel",
                        data=buffer_excel.getvalue(),
                        file_name=f"Incoming_Report_{selected_project}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True
                    )
                else:
                    st.info(t("No incoming records found", "لا توجد سجلات وارد لهذا المشروع"))
            except Exception as e:
                st.error(f"خطأ في قاعدة البيانات: {e}")

        # =========================================================
        # =========================================================
        # 📤 2. تقرير الصادر (حركات الصرف) - النسخة المعتمدة النهائية
        # =========================================================
        elif report_type == t("Outgoing Transactions (OUT)", "تقرير الصادر (حركات الصرف)"):
            st.subheader(f"📤 {report_type} - {selected_project}")
            
            # استعلام يقرأ العمود الصحيح 'person' ويحسب الإجمالي بدقة من قاعدة البيانات
            query = f"""
                SELECT date as 'التاريخ', doc_no as 'رقم المستند', code as 'الكود', 
                       item as 'المادة', qty as 'الكمية', price as 'السعر', 
                       person as 'اسم المستلم', project as 'المشروع',
                       (qty * price) as 'total'
                FROM transactions 
                WHERE type='OUT' {project_filter} 
                ORDER BY date DESC
            """
            
            try:
                df_out = pd.read_sql(query, engine, params=params)
                
                if not df_out.empty:
                    # تعديل اسم عمود الإجمالي للعربية في العرض فقط
                    df_display = df_out.rename(columns={'total': 'الإجمالي'})
                    st.dataframe(df_display, use_container_width=True)
                    
                    # 🟢 تصدير التقرير الرسمي الشامل إلى Excel
                    buffer_excel = io.BytesIO()
                    with pd.ExcelWriter(buffer_excel, engine='xlsxwriter') as writer:
                        df_out.to_excel(writer, sheet_name='Outgoing_Report', index=False)
                    
                    st.download_button(
                        label="📥 تصدير تقرير الصادر الحالي إلى Excel",
                        data=buffer_excel.getvalue(),
                        file_name=f"Outgoing_Report_{selected_project}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True
                    )
                else:
                    st.info(t("No outgoing records found", "لا توجد سجلات صرف لهذا المشروع"))
            except Exception as e:
                st.error(f"خطأ في قاعدة البيانات: {e}")
       
     
    elif menu_key == "import_export":
        st.header(t("📥 Import & Export Data", "📥 استيراد وتصدير البيانات"))

        # جلب المشاريع الحالية للمستخدم
        user_projects = get_user_projects(st.session_state['username'])

        # إضافة المستودع الرئيسي يدوياً للقائمة لتظهر في الخيارات
        if "Main Warehouse" not in user_projects:
            user_projects.insert(0, "Main Warehouse")

        if not user_projects:
            st.warning(t("No assigned projects found.", "لا توجد مشاريع مرتبطة بحسابك."))
        else:
            # الآن سيظهر "Main Warehouse" كخيار أول في القائمة المنسدلة
            target_project = st.selectbox(t("Select Target Project", "اختر المشروع المستهدف"), user_projects)

            tab1, tab2 = st.tabs([t("Import (Excel)", "استيراد (إكسل)"), t("Export (Excel)", "تصدير (إكسل)")])

            # --- قسم الاستيراد ---
            with tab1:
                st.subheader(t("Import to Project", "استيراد بيانات للمشروع"))
                up_file = st.file_uploader(t("Upload Excel File", "رفع ملف إكسل للمخزن"), type=["xlsx"])
                
                if up_file:
                    df_upload = pd.read_excel(up_file)
                    
                    # تنظيف الأعمدة الرقمية
                    numeric_cols = ['qty', 'price', 'main_q', 'main_qty'] 
                    for col in numeric_cols:
                        if col in df_upload.columns:
                            df_upload[col] = df_upload[col].astype(str).str.extract(r'(\d+\.?\d*)')
                            df_upload[col] = pd.to_numeric(df_upload[col], errors='coerce').fillna(0)
                    
                    df_upload = df_upload.fillna("")
                    df_upload['project'] = target_project
                    
                    # التحقق من وجود عمود المورد في الإكسل المرفوع لمنع توقف السيرفر
                    if 'supplier' not in df_upload.columns:
                        df_upload['supplier'] = ""
                    
                    total_rows = len(df_upload)
                    st.info(f"📊 تم اكتشاف {total_rows} بند لمشروع: {target_project}")
                    st.dataframe(df_upload.head(5))
                    
                    if st.session_state.get("import_pdf"):
                        st.download_button(
                            label="📥 تحميل سند الاستلام PDF",
                            data=st.session_state["import_pdf"],
                            file_name="Import_Receipt.pdf",
                            mime="application/pdf",
                            use_container_width=True
                        ) 

                    # أزرار التحكم في العمليات
                    col_btn1, col_btn2 = st.columns(2)
                    
                    with col_btn1:
                        btn_confirm = st.button(t(f"Confirm Import {total_rows} Items", f"تأكيد استيراد {total_rows} بند"), use_container_width=True)
                    
                    with col_btn2:
                        btn_delete_last = st.button(t("Delete Last Import", "🗑️ حذف آخر عملية استيراد"), use_container_width=True, type="secondary")

                    # رسالة النجاح بعد إعادة التحميل
                    if st.session_state.get("import_success_msg"):
                        st.success(st.session_state.pop("import_success_msg"))

                    # 1. تنفيذ عملية الاستيراد عند الضغط على تأكيد (سريع جداً - دفعة واحدة)
                    if btn_confirm:
                        try:
                            import random
                            doc_no = random.randint(100000, 999999)
                            imported_items = []
                            trans_rows = []
                            to_insert = []
                            to_update = []

                            conn = get_db_connection()
                            cursor = conn.cursor()

                            # جلب جميع الأصناف الموجودة في المشروع المستهدف باستعلام واحد فقط
                            cursor.execute(
                                "SELECT code, id FROM inventory WHERE project=%s OR project_name=%s",
                                (target_project, target_project)
                            )
                            existing_map = {str(r[0]).strip(): r[1] for r in cursor.fetchall()}

                            for _, row in df_upload.iterrows():
                                code_val = str(row['code']).strip()
                                if not code_val or code_val == 'nan':
                                    continue
                                item_val = str(row['item']).strip()
                                qty_val = float(row['qty'])
                                unit_val = str(row['unit']).strip()
                                price_val = float(row['price'])
                                supplier_val = str(row.get('supplier', '')).strip()

                                imported_items.append({
                                    "code": code_val,
                                    "item": item_val,
                                    "qty": qty_val,
                                    "unit": unit_val,
                                    "project": target_project
                                })

                                if code_val in existing_map:
                                    to_update.append((qty_val, existing_map[code_val]))
                                else:
                                    to_insert.append((
                                        code_val, item_val, qty_val, unit_val,
                                        price_val, supplier_val, target_project, target_project
                                    ))

                                trans_rows.append((
                                    doc_no, code_val, item_val, qty_val,
                                    price_val, target_project, supplier_val
                                ))

                            # تنفيذ التحديثات والإضافات دفعة واحدة (Batch)
                            if to_update:
                                cursor.executemany("UPDATE inventory SET qty = qty + %s WHERE id=%s", to_update)
                            if to_insert:
                                cursor.executemany("""
                                    INSERT INTO inventory
                                    (code, item, qty, unit, price, supplier, project, project_name)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                                """, to_insert)
                            if trans_rows:
                                cursor.executemany("""
                                    INSERT INTO transactions
                                    (date, doc_no, code, item, qty, price, project, supplier, type)
                                    VALUES (NOW(), %s, %s, %s, %s, %s, %s, %s, 'IN')
                                """, trans_rows)

                            st.session_state["last_doc_no"] = doc_no
                            conn.commit()
                            cursor.close()
                            conn.close()
                            st.cache_data.clear()

                            # إنشاء الـ PDF بأمان
                            try:
                                pdf_buffer = generate_issue_pdf_web(
                                    recipient="المستودع",
                                    project=target_project,
                                    doc_no=doc_no,
                                    title="سند استلام مواد",
                                    cart_items_list=imported_items
                                )
                                if pdf_buffer:
                                    st.session_state["import_pdf"] = pdf_buffer.getvalue()
                            except Exception as pdf_error:
                                st.warning(f"تم الاستيراد بنجاح ولكن فشل توليد ملف PDF: {pdf_error}")

                            st.session_state["import_success_msg"] = t(
                                "✅ Data imported successfully!",
                                f"✅ تم استيراد {len(imported_items)} بند بنجاح بمستند رقم ({doc_no}) وتحديث المخزن!"
                            )
                            st.rerun()

                        except Exception as e:
                            st.error(f"❌ خطأ أثناء الاستيراد: {e}")


                    # 2. تنفيذ عملية الحذف والتراجع عند الضغط على زر الحذف
                    if btn_delete_last:
                        last_doc = st.session_state.get("last_doc_no")
                        if not last_doc:
                            st.warning(t("No recent import transaction found to delete in this session.", "لا توجد عملية استيراد حديثة مسجلة في هذه الجلسة لحذفها."))
                        else:
                            try:
                                import time
                                conn = get_db_connection()
                                cursor = conn.cursor()
                                
                                # جلب الحركات الخاصة بهذا المستند لخصمها من المخزن أولاً
                                cursor.execute("SELECT code, qty, project FROM transactions WHERE doc_no=%s AND type='IN'", (last_doc,))
                                items_to_subtract = cursor.fetchall()
                                
                                if items_to_subtract:
                                    for code_val, qty_val, proj_val in items_to_subtract:
                                        cursor.execute(
                                            "UPDATE inventory SET qty = GREATEST(0, qty - %s) WHERE code=%s AND project=%s",
                                            (qty_val, code_val, proj_val)
                                        )
                                
                                # حذف الحركات نهائياً من جدول الحركات
                                cursor.execute("DELETE FROM transactions WHERE doc_no=%s", (last_doc,))
                                
                                conn.commit()
                                conn.close()
                                
                                # تنظيف الجلسة
                                st.session_state["last_doc_no"] = None
                                if "import_pdf" in st.session_state:
                                    del st.session_state["import_pdf"]
                                    
                                st.success(t(f"Successfully deleted import document {last_doc} and adjusted inventory!", f"🗑️ تم حذف مستند الاستيراد رقم {last_doc} بنجاح وتعديل كميات المخزن تلقائياً!"))
                                time.sleep(1)
                                st.rerun()
                                
                            except Exception as e:
                                st.error(f"خطأ أثناء حذف البيانات: {e}")

            # --- قسم التصدير ---
            with tab2:
                st.subheader(t("Export Project Data", "تصدير بيانات المشروع"))
                if st.button(t(f"Prepare Export for {target_project}", f"تجهيز ملف تصدير لـ {target_project}")):
                    query = "SELECT * FROM inventory WHERE project = %s"

                                    

                                


    elif menu_key == "settings":
        if st.session_state['user_role'] == 'admin':
            t1, t2, t3 = st.tabs([
                t("Settings", "الإعدادات"),
                t("Users", "المستخدمين"),
                t("Backup", "النسخ")
            ])

            # =========================
            # 🔹 Tab 1 - Settings
            # =========================
            with t1:
                with st.form("set_f"):
                    c_n = st.text_input(
                        t("Company", "الشركة"),
                        get_setting("company")
                    )

                    addr = st.text_input(
                        t("Address", "العنوان"),
                        get_setting("addr1")
                    )

                    logo = st.file_uploader(
                        t("Logo", "الشعار"),
                        type=["jpg", "png"]
                    )

                    watermark = st.file_uploader(
                        t("Watermark Logo", "الشعار المائي"),
                        type=["jpg", "png"]
                    )

                    if st.form_submit_button(t("Save", "حفظ")):
                        set_setting("company", c_n)
                        set_setting("addr1", addr)

                        if logo:
                            # 🔹 تعديل سحابي: حفظ الشعار باسم ثابت ومباشر في المجلد الرئيسي لسهولة قراءته بالفاتورة
                            logo_path = "logo.png"
                            with open(logo_path, "wb") as f:
                                f.write(logo.getbuffer())
                            set_setting("logo", logo_path)

                        if watermark:
                            # 🔹 تعديل سحابي: حفظ الشعار المائي باسم ثابت ومباشر
                            watermark_path = "watermark.png"
                            with open(watermark_path, "wb") as f:
                                f.write(watermark.getbuffer())
                            set_setting("watermark", watermark_path)

                        st.success("✅ تم حفظ الإعدادات والشعارات السحابية بنجاح!")
                        st.rerun()

                # ➕ إضافة مشروع جديد
                # =================================================
                st.divider()

                st.subheader("➕ إضافة مشروع جديد")

                new_project_name = st.text_input(
                    "اسم المشروع الجديد"
                )

                if st.button("➕ إنشاء المشروع"):

                    if new_project_name.strip():

                        if add_project(new_project_name.strip()):

                            st.success("✅ تم إنشاء المشروع بنجاح")

                            st.rerun()

                        else:
                            st.error("❌ فشل إنشاء المشروع")

                    else:
                        st.warning("أدخل اسم المشروع")

            # =========================
            # 🔹 Tab 2 - Users & Permissions
            # =========================
            with t2:
                st.subheader(t("Add New User", "إضافة مستخدم جديد"))
                add_user_web_ui()

                st.divider()
                st.subheader(t("Manage Users & Full Permissions", "إدارة المستخدمين والصلاحيات الشاملة"))

                all_menu_map = {
                    "inventory": t("📦 Inventory", "📦 المخزن"),
                    "issue_invoice": t("🧾 Issue Invoice", "🧾 صرف فاتورة"),
                    "invoice_mgmt": t("📄 Invoice Management", "📄 إدارة الفواتير"),
                    "reports": t("📊 Reports", "📊 التقارير"),
                    "import_export": t("📁 Import/Export Excel", "📁 استيراد/تصدير"),
                    "stock_audit": t("📋 Stock Audit", "📋 جرد المخزون"),
                    "supplier_receipts": t("📂 Supplier Receipts", "📂 سندات الموردين"),
                    "equipment_custody": t("📂 equipment_custody", "📂العهد"),
                    "settings": t("⚙️ Settings & Users", "⚙️ الإعدادات")
                }

                all_users = get_all_users_list()
                if all_users:
                    target_user = st.selectbox(t("Select User", "اختر المستخدم للتعديل"), all_users)
                    current_user_menus = get_user_menu_perms(target_user)
                    current_user_projs = get_user_projects(target_user)

                    with st.form("master_user_edit_form"):
                        col1, col2 = st.columns(2)
                        with col1:
                            new_name = st.text_input(t("Username", "اسم المستخدم"), value=target_user)
                        with col2:
                            new_pass = st.text_input(
                                t("New Password", "كلمة مرور جديدة"),
                                type="password",
                                help="أدخل كلمة مرور لتشفيرها بـ bcrypt وإصلاح خطأ Salt"
                            )

                        st.write("---")

                        valid_defaults = [m for m in current_user_menus if m in all_menu_map]

                        selected_menus = st.multiselect(
                            t("Allowed Menus", "القوائم المسموحة"),
                            options=list(all_menu_map.keys()),
                            default=valid_defaults,
                            format_func=lambda x: all_menu_map[x]
                        )

                        selected_projs = st.multiselect(
                            t("Allowed Projects", "المشاريع المسموحة"),
                            options=get_system_projects(),
                            default=current_user_projs
                        )

                        new_proj_manual = st.text_input(t("Add Project Manually", "إضافة اسم مشروع جديد يدوياً"))

                        if st.form_submit_button(t("Save All Permissions", "حفظ كافة التغييرات")):
                            try:
                                conn = get_db_connection()
                                c = conn.cursor()

                                # أ. تحديث وتشفير الباسورد بـ bcrypt
                                if new_pass:
                                    import bcrypt
                                    hashed_pw = bcrypt.hashpw(new_pass.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
                                    c.execute("UPDATE users SET password = %s WHERE username = %s", (hashed_pw, target_user))

                                # ب. تحديث الاسم (مع فحص التكرار)
                                if new_name != target_user:
                                    c.execute("SELECT username FROM users WHERE username = %s", (new_name,))
                                    if c.fetchone():
                                        st.error("اسم المستخدم محجوز مسبقاً")
                                        st.stop()
                                    c.execute("UPDATE users SET username = %s WHERE username = %s", (new_name, target_user))
                                    c.execute("UPDATE project_permissions SET username = %s WHERE username = %s", (new_name, target_user))
                                    c.execute("UPDATE user_menu_permissions SET username = %s WHERE username = %s", (new_name, target_user))

                                # ج. تحديث صلاحيات القوائم
                                c.execute("DELETE FROM user_menu_permissions WHERE username = %s", (new_name,))
                                for m in selected_menus:
                                    c.execute("INSERT INTO user_menu_permissions (username, menu_name) VALUES (%s, %s)", (new_name, m))

                                # د. تحديث صلاحيات المشاريع
                                c.execute("DELETE FROM project_permissions WHERE username = %s", (new_name,))
                                final_projs = set(selected_projs)
                                if new_proj_manual.strip():
                                    final_projs.add(new_proj_manual.strip())
                                for p in final_projs:
                                    c.execute("INSERT INTO project_permissions (username, project_name) VALUES (%s, %s)", (new_name, p))

                                conn.commit()
                                st.success("✅ تم تحديث الصلاحيات وتصفية القيم القديمة بنجاح!")
                                st.rerun()
                            except Exception as e:
                                st.error(f"Error: {str(e)}")
                            finally:
                                conn.close()
            # 🔹 Tab 3 - Backup
            # =========================
            with t3:
                backup_database_web()

            # =========================
            # 🔴 Admin Actions
            # =========================
            st.divider()
            st.subheader(t("⚠️ Admin Actions", "⚠️ إجراءات المسؤول"))

            # -------- Delete All Inventory --------
            if st.button(t("🗑 Delete All Inventory", "🗑 حذف كل المخزون")):
                st.session_state["confirm_delete_inventory"] = True

            if st.session_state.get("confirm_delete_inventory"):
                st.warning(t("⚠️ This will delete ALL inventory permanently!", "⚠️ سيتم حذف كل المخزون نهائيًا!"))

                if st.button(t("✅ Confirm Delete Inventory", "✅ تأكيد حذف المخزون")):
                    try:
                        conn = get_db_connection()
                        c = conn.cursor()

                        # تصفير جدول المخزون والعداد (ID)
                        try:
                            c.execute("TRUNCATE TABLE inventory")
                            c.execute("TRUNCATE TABLE inventory_logs")
                        except:
                            # في حال استخدام SQLite
                            c.execute("DELETE FROM inventory")
                            c.execute("DELETE FROM inventory_logs")
                            c.execute("DELETE FROM sqlite_sequence WHERE name IN ('inventory', 'inventory_logs')")
                        
                        conn.commit()
                        st.success(t("✅ All inventory & IDs reset", "✅ تم حذف المخزون وتصفير الـ ID"))
                        st.session_state["confirm_delete_inventory"] = False
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {str(e)}")
                    finally:
                        c.close()
                        conn.close()

            # -------- Delete All Transactions --------
            if st.button(t("🗑 Delete All Transactions", "🗑 حذف كل الفواتير")):
                st.session_state["confirm_delete_transactions"] = True

            if st.session_state.get("confirm_delete_transactions"):
                st.warning(t("⚠️ This will delete ALL invoices permanently!", "⚠️ سيتم حذف كل الفواتير نهائيًا!"))

                if st.button(t("✅ Confirm Delete Transactions", "✅ تأكيد حذف الفواتير")):
                    try:
                        conn = get_db_connection()
                        c = conn.cursor()

                        # تصفير جدول العمليات والعداد (ID)
                        try:
                            c.execute("TRUNCATE TABLE transactions")
                        except:
                            # في حال استخدام SQLite
                            c.execute("DELETE FROM transactions")
                            c.execute("DELETE FROM sqlite_sequence WHERE name='transactions'")

                        conn.commit()
                        st.success(t("✅ All invoices & IDs reset", "✅ تم حذف كل الفواتير وتصفير الـ ID"))
                        st.session_state["confirm_delete_transactions"] = False
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {str(e)}")
                    finally:
                        c.close()
                        conn.close()

    elif menu_key == "stock_audit":
        st.header(t("🏢 ERP Stock Audit System", "🏢 نظام جرد احترافي"))

        search_audit = st.text_input(
            t("Search by Code or Name", "ابحث بالكود أو الاسم")
        )

        if search_audit:
            query = """
                SELECT id, code, item, qty, price
                FROM inventory
                WHERE code LIKE %s
                OR item LIKE %s
                ORDER BY item ASC
            """
            like_value = f"%{search_audit}%"

            df_items = pd.read_sql(
                query,
                engine,
                params=(like_value, like_value)
            )

            if not df_items.empty:
                # دمج الكود والاسم بـ 12 مسافة (العرض فقط)
                spacer = " " * 12
                df_items["display_text"] = df_items["code"].astype(str) + spacer + df_items["item"]

                selected_display = st.selectbox(
                    t("Select Item", "اختر الصنف"),
                    df_items["display_text"]
                )

                # استخراج السطر المختار
                selected_row = df_items[df_items["display_text"] == selected_display].iloc[0]

                selected_code = selected_row["code"]
                system_qty = float(selected_row["qty"])
                item_name = selected_row["item"]
                
          

                st.divider()

                col1, col2 = st.columns(2)

                with col1:
                    st.info(
                        t(
                            f"System Quantity: {system_qty}",
                            f"الكمية المسجلة: {system_qty}"
                        )
                    )

                with col2:
                    real_qty = st.number_input(
                        t("Real Quantity", "الكمية الفعلية"),
                        min_value=0.0,
                        value=system_qty
                    )

                difference = real_qty - system_qty

                if difference > 0:
                    st.success(f"Increase: +{difference}")
                elif difference < 0:
                    st.error(f"Decrease: {difference}")
                else:
                    st.warning(t("No difference", "لا يوجد فرق"))

                # -------- ERP FIELDS --------
                reason = st.selectbox(
                    t("Audit Reason", "سبب الجرد"),
                    ["Damage", "Loss", "Entry Error", "Adjustment", "Other"]
                )

                employee = st.text_input(
                    t("Employee Name", "اسم الموظف")
                )

                if st.button(t("Apply ERP Audit", "تنفيذ الجرد الاحترافي")):

                    if difference != 0 and employee:
                        audit_no = generate_audit_number()

                        try:
                            # استخدام engine.begin لضمان تنفيذ العمليات أو التراجع عنها في حال الخطأ
                            with engine.begin() as conn:
                                # 1. تحديث المخزون
                                conn.execute(
                                    text("UPDATE inventory SET qty=:qty WHERE code=:code"),
                                    {"qty": real_qty, "code": selected_code}
                                )

                                # 2. تسجيل في log
                                conn.execute(text("""
                                    INSERT INTO stock_audit_log 
                                    (audit_no, code, item, system_qty, real_qty, difference, reason, employee)
                                    VALUES (:audit_no, :code, :item, :system_qty, :real_qty, :difference, :reason, :employee)
                                """), {
                                    "audit_no": audit_no,
                                    "code": selected_code,
                                    "item": item_name,
                                    "system_qty": system_qty,
                                    "real_qty": real_qty,
                                    "difference": difference,
                                    "reason": reason,
                                    "employee": employee
                                })

                                # 3. تسجيل حركة
                                # 3. تسجيل حركة (بدون عمود total)
                                movement_type = "AUDIT-IN" if difference > 0 else "AUDIT-OUT"
                                conn.execute(text("""
                                    INSERT INTO transactions 
                                    (date, doc_no, type, code, item, qty, price)
                                    VALUES (NOW(), :doc_no, :type, :code, :item, :qty, :price)
                                """), {
                                    "doc_no": audit_no,
                                    "type": movement_type,
                                    "code": selected_code,
                                    "item": item_name,
                                    "qty": abs(difference),
                                    "price": float(selected_row["price"])
                                })

                            st.success(f"Audit Completed ✔️ ({audit_no})")
                            st.rerun()
                            
                        except Exception as e:
                            st.error(f"Error: {e}")

                    else:
                        st.warning(t("Please enter employee name and ensure quantity changed.", "يرجى إدخال اسم الموظف والتأكد من تغيير الكمية"))


# -------------------------------
    # -------------------------------
# 4️⃣ Supplier Receipts Module
# -------------------------------
    elif menu_key == "supplier_receipts":
        st.header(t("📂 Supplier Receipts", "📂 سندات الموردين"))

        # التحقق من تسجيل الدخول
        current_user = st.session_state.get('username', None)
        if not current_user:
            st.warning(t("Please log in to access supplier receipts", "الرجاء تسجيل الدخول للوصول إلى سندات الموردين"))
            st.stop()

        # 1️⃣ جلب بيانات المشاريع والموردين وتجهيز القواميس
        projects = []
        project_id_map = {}
        vendors = []

        try:
            conn = get_db_connection()
            with conn.cursor(dictionary=True) as cursor:
                # جلب المشاريع بدون تكرار
                cursor.execute("SELECT DISTINCT id, project_name FROM project_permissions ORDER BY project_name ASC")
                projects = cursor.fetchall()
            
                # جلب الموردين المتاحين
                cursor.execute("SELECT vendor_name FROM vendors ORDER BY vendor_name ASC")
                vendors = cursor.fetchall()
            
            project_id_map = {p["project_name"]: p["id"] for p in projects}
        except Exception as e:
            st.error(f"DB Error: {e}")
        finally:
            if conn:
                conn.close()

        project_names = sorted(list(set([p["project_name"] for p in projects])))
        vendor_names = [v["vendor_name"] for v in vendors]

        # 2️⃣ بناء النموذج الذكي (Smart Form)
        st.subheader(t("📝 Register New Receipt", "📝 تسجيل سند جديد"))

        selected_date = st.date_input(t("Date", "التاريخ"), format="YYYY-MM-DD")
        
        # صندوق المورد الذكي: يدعم كتابة اسم جديد غير مدرج بالقائمة
        vendor_input = st.selectbox(
            t("Select or Type Vendor Name", "اختر المورد أو اكتب اسماً جديداً"),
            options=[""] + vendor_names + ["➕ إضافة مورد جديد..."],
            index=0
        )

        selected_vendor = ""
        if vendor_input == "➕ إضافة مورد جديد...":
            selected_vendor = st.text_input(t("Type New Vendor Name", "اكتب اسم المورد الجديد هنا:")).strip()
        else:
            selected_vendor = vendor_input

        # صندوق اختيار المشروع بالبحث
        project_name_input = st.selectbox(
            t("Select Project Code", "اختر رمز المشروع"),
            options=[""] + project_names,
            index=0
        )

        # حقل رفع ملفات الـ PDF
        uploaded_files = st.file_uploader(
            t("Upload PDF Files", "رفع ملفات PDF"),
            type=["pdf"],
            accept_multiple_files=True
        )
        
        # زر الحفظ والمعالجة
        if st.button(t("Save and Process", "حفظ ومعالجة البيانات")):
            if not selected_vendor or not project_name_input or not uploaded_files:
                st.error(t("Please fill in all fields and upload files.", "الرجاء تعبئة جميع الحقول ورفع الملفات."))
            else:
                project_id = project_id_map.get(project_name_input)
                project_dir = os.path.join("project_uploads", project_name_input)
                os.makedirs(project_dir, exist_ok=True)

                conn = get_db_connection()
                cursor = conn.cursor()
            
                date_str = selected_date.strftime("%Y-%m-%d")

                # فحص وإضافة المورد تلقائياً لقاعدة البيانات إذا كان جديداً
                if selected_vendor not in vendor_names:
                    try:
                        cursor.execute("INSERT IGNORE INTO vendors (vendor_name) VALUES (%s)", (selected_vendor,))
                        conn.commit()
                    except Exception as ex:
                        print(f"Error saving new vendor: {ex}")

                # معالجة الملفات المرفوعة وتسميتها ذكياً
                for uploaded_file in uploaded_files:
                    fname_lower = uploaded_file.name.lower()

                    if fname_lower.endswith(".pdf"):
                        # صياغة الاسم الجديد تلقائياً: Vendor Name - Date - Project Name.pdf
                        new_filename = f"{selected_vendor} - {date_str} - {project_name_input}.pdf"
                        # تنظيف الاسم من الرموز غير المسموحة في نظام التشغيل
                        clean_name = "".join([c for c in new_filename if c.isalnum() or c in "._- "]).strip()
                        dst_path = os.path.join(project_dir, clean_name)

                        # حفظ الملف في المجلد الفعلي
                        with open(dst_path, "wb") as f:
                            f.write(uploaded_file.getbuffer())

                        # تسجيل الملف في قاعدة البيانات
                        cursor.execute("""INSERT IGNORE INTO supplier_documents
                            (project_id, file_name, file_path, file_size, uploaded_by)
                            VALUES (%s, %s, %s, %s, %s)""",
                            (project_id, clean_name, dst_path, uploaded_file.size, current_user))
                        
                        st.success(f"✅ {clean_name}")

                conn.commit()
                cursor.close()
                conn.close()
                st.rerun()

        # 3️⃣ عرض وتصفح السندات مع تصفية حية ذكية أثناء الكتابة
        st.divider()
        st.subheader(t("📂 Browse & Download Receipts", "📂 تصفح وتحميل السندات"))
        
        search_project_select = st.selectbox(
            t("Select Project to View Files", "اختر المشروع لعرض ملفاته"),
            options=[""] + project_names,
            key="search_project_select"
        )

        if search_project_select:
            project_dir = os.path.join("project_uploads", search_project_select)
            files_list = [f for f in os.listdir(project_dir) if f.lower().endswith(".pdf")] if os.path.exists(project_dir) else []

            # صندوق البحث بمجرد الكتابة لتصفية المورد أو التاريخ أو الملف
            search_pdf = st.text_input(t("Search by Vendor, Date, or File Name", "بحث باسم المورد، التاريخ، أو اسم الملف"))
            # ... كود الفلترة وصندوق البحث ...
            filtered_files = [f for f in files_list if search_pdf.lower() in f.lower()] if search_pdf else files_list

            from streamlit_pdf_viewer import pdf_viewer

            for fname in filtered_files:
                fpath = os.path.join(project_dir, fname)
                
                # استخدام اسم الملف كمفتاح فريد وآمن للـ session_state والـ buttons
                safe_key = fname.replace(".", "_").replace(" ", "_").replace("-", "_")
                
                state_key = f"view_pdf_{safe_key}"
                if state_key not in st.session_state:
                    st.session_state[state_key] = False

                st.markdown("---")
                with st.expander(f"📄 {fname}", expanded=False):
                    col1, col2 = st.columns(2)

                    with col1:
                        # تعديل الـ key هنا
                        if st.button(t("👁️ Preview", "👁️ معاينة"), key=f"btn_pre_{safe_key}"):
                            st.session_state[state_key] = not st.session_state[state_key]

                    with col2:
                        with open(fpath, "rb") as f:
                            # تعديل الـ key هنا لزر التحميل
                            st.download_button(
                                t("📥 Download", "📥 تحميل"), 
                                f.read(), 
                                file_name=fname, 
                                key=f"btn_dl_{safe_key}",
                                mime="application/pdf"
                            )

                    # المعاينة باستخدام الـ safe_key ومفتاح مخصص للـ pdf_viewer
                    if st.session_state[state_key] and os.path.exists(fpath):
                        pdf_viewer(fpath, width=700, height=800, key=f"viewer_{safe_key}")


    elif menu_key == "equipment_custody":

        # 1. تهيئة متغيرات الجلسة
        if "custody_cart" not in st.session_state:
            st.session_state["custody_cart"] = []

        if "pdf_blob" not in st.session_state:
            st.session_state["pdf_blob"] = None

        # دالة جلب البيانات
        def get_known_recipients():
            try:
                conn = get_db_connection()

                if not conn:
                    return []

                cursor = conn.cursor(dictionary=True)

                cursor.execute("""
                    SELECT recipient, national_id, project 
                    FROM equipment_custody 
                    GROUP BY recipient, national_id, project
                """)

                data = cursor.fetchall()

                conn.close()

                return data

            except:
                return []

        st.header(t("📋 Equipment Custody Management", "📋 إدارة العهدة"))

        known_users = get_known_recipients()

        search_options = {
            f"{u['recipient']} | {u['national_id']}": u
            for u in known_users
        }

        tab_add, tab_search, tab_report, tab_alerts = st.tabs([
            t("➕ New Entry", "➕ حركة جديدة"),
            t("🔍 Manage", "🔍 إدارة المراجعة"),
            t("📊 Report", "📊 جرد صافي العهدة"),
            t("⚠️ Alerts", "⚠️ تنبيهات التأخير")
        ])

     
        # ------------------- التبويب الأول: إضافة عهدة (إزاحة 8 مسافات) -------------------
        with tab_add:
            # زر تصفير العمليات (12 مسافة مع خاصية width='stretch')
            if st.button(t("🆕 New Receipt", "🆕 سند جديد / تصفير"), width='stretch', key="reset_custody"):
                st.session_state["custody_cart"] = []
                st.session_state["pdf_blob"] = None
                st.rerun()

            # عرض زر تحميل الـ PDF (12 مسافة)
            if st.session_state.get("pdf_blob"):
                st.download_button(
                    label="📥 تحميل السند PDF", 
                    data=st.session_state["pdf_blob"], 
                    file_name="Receipt.pdf", 
                    mime="application/pdf", 
                    width='stretch', 
                    type="primary"
                )
                st.divider()

            col_m1, col_m2 = st.columns(2)
            with col_m1: 
                m_type = st.selectbox(t("Type", "نوع الحركة"), ["OUT", "IN"], format_func=lambda x: "إعطاء عهدة (OUT)" if x=="OUT" else "إرجاع عهدة (IN)")
            
            # تحسين البحث والاختيار (12 مسافة)
            selected_option = st.selectbox(t("Search Name/ID", "ابحث عن مستلم (اسم/هوية)"), options=[""] + list(search_options.keys()))
            new_name = st.text_input(t("Or New Name", "أو اسم مستلم جديد"))
            
            if new_name:
                final_recipient, default_id, default_pj = new_name, "", ""
            elif selected_option and selected_option != "":
                u_d = search_options[selected_option]
                final_recipient, default_id, default_pj = u_d['recipient'], u_d['national_id'], u_d['project']
            else:
                final_recipient, default_id, default_pj = "", "", ""

            # حقول الإدخال (12 مسافة)
            c_id, c_pj, c_it = st.columns(3)
            with c_id: cust_id = st.text_input(t("ID No", "رقم الهوية"), value=default_id, key="c_id_input")
            with c_pj: cust_project = st.text_input(t("Project", "المشروع"), value=default_pj, key="c_pj_input")
            with c_it: cust_item = st.text_input(t("Item", "المعدة / الجهاز"), key="c_item_input")

            c_qty, c_date = st.columns(2)
            with c_qty: 
                st.markdown('<div style="margin-top: 12px;"></div>', unsafe_allow_html=True)
                cust_qty = st.number_input(t("Qty", "الكمية"), min_value=1.0, value=1.0)
            with c_date: 
                st.markdown('<div style="margin-top: 12px;"></div>', unsafe_allow_html=True)
                cust_date = st.date_input(t("Date", "التاريخ"))

            # زر الإضافة (12 مسافة مع خاصية width='stretch')
            if st.button(t("➕ Add to List", "➕ إضافة للقائمة"), width='stretch'):
                if final_recipient and cust_item and cust_id:
                    st.session_state["custody_cart"].append({
                        "item": cust_item, "qty": cust_qty, "date": str(cust_date), 
                        "proj": cust_project, "recipient": final_recipient, "id": cust_id, "type": m_type
                    })
                    st.success(t("Added to list", "تمت الإضافة للقائمة"))
                    st.rerun()
                else:
                    st.error(t("Please fill Name, ID and Item", "يرجى إكمال الاسم والهوية والصنف"))
        if st.session_state["custody_cart"]:
            st.divider()
            st.subheader(t("Items in Receipt", "الأصناف في السند الحالي"))
            st.table(pd.DataFrame(st.session_state["custody_cart"]))
            
            if st.button(t("✅ Final Save & Generate", "✅ حفظ نهائي واستخراج السند"), type="primary", use_container_width=True):
                try:
                    conn = get_db_connection()
                    cursor = conn.cursor()
                    
                    # ترقيم السندات
                    current_year = datetime.now().year
                    last_val = get_setting("last_cust_no") or "0"
                    new_no = int(last_val) + 1
                    
                    # تمييز نوع السند
                    is_return = any(row['type'] == 'IN' for row in st.session_state["custody_cart"])
                    doc_no = f"RET-{current_year}-{new_no:04d}" if is_return else f"{current_year}-{new_no:04d}"
                    doc_title = t("Return Note", "سند مرتجع عهدة") if is_return else t("Custody Note", "سند استلام عهدة")

                    for row in st.session_state["custody_cart"]:
                        cursor.execute("""
                            INSERT INTO equipment_custody (recipient, national_id, project, item, qty, move_type, custody_date, doc_no)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                        """, (row['recipient'], row['id'], row['proj'], row['item'], row['qty'], row['type'], row['date'], doc_no))
                    
                    conn.commit()
                    set_setting("last_cust_no", str(new_no))
                    
                    # توليد الملف
                    pdf_buf = generate_custody_pdf_web(
                        final_recipient, cust_id, cust_project, doc_no, doc_title, 
                        st.session_state["custody_cart"]
                    )
                    
                    if pdf_buf:
                        st.session_state["pdf_blob"] = pdf_buf.getvalue()
                        st.session_state["custody_cart"] = [] # تصفير السلة بعد الحفظ
                        conn.close()
                        st.rerun()
                            
                except Exception as e: 
                    st.error(f"Error during save: {e}")



        # ------------------- التبويب الثاني: البحث والمراجعة (4 مسافات) -------------------
        # ------------------- التبويب الثاني: البحث والمراجعة (إزاحة 8 مسافات) -------------------
        with tab_search:
            st.subheader(t("🔍 Manage & Review", "🔍 مراجعة الحركات"))
            
            # --- قسم تصفير وحذف السجلات كاملة لمشروع جديد ---
            st.markdown("---")
            st.warning("⚠️ **منطقة خطرة:** يمكنك هنا مسح جميع السجلات لتصفير العهدة والبدء في مشروع جديد.")
            
            # تأكيد الأمان لمنع الحذف بالخطأ
            confirm_delete = st.checkbox("أوافق على حذف جميع سجلات العهدة الحالية نهائياً لتصفير النظام")
            
            if st.button("🗑️ حذف السجلات وتصفير العهدة بالكامل", type="primary", use_container_width=True, disabled=not confirm_delete):
                try:
                    conn = get_db_connection()
                    cursor = conn.cursor()
                    
                    # تنفيذ أمر الحذف لجميع البيانات داخل الجدول
                    cursor.execute("DELETE FROM equipment_custody")
                    
                    # تصفير عداد ترقيم السندات أيضاً لتبدأ السندات من جديد
                    set_setting("last_cust_no", "0")
                    
                    conn.commit()
                    conn.close()
                    
                    st.success("✅ تم حذف جميع السجلات وتصفير العهدة بنجاح! السجل الآن نظيف وجاهز لمشروع جديد.")
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ حدث خطأ أثناء محاولة مسح البيانات: {e}")
            st.markdown("---")
            
            # --- قسم البحث وعرض البيانات الحالي ---
            search_query = st.text_input(t("Search...", "ابحث باسم المستلم، الهوية، أو المعدة"), key="search_cust_review")
            
            try:
                conn = get_db_connection()
                cursor = conn.cursor(dictionary=True)
                
                # استعلام جلب البيانات مع الفلترة (12 مسافة)
                sql = """
                    SELECT *, 
                    CASE WHEN move_type = 'OUT' THEN '📥 إعطاء' ELSE '📤 إرجاع' END as status_display 
                    FROM equipment_custody 
                    WHERE recipient LIKE %s OR national_id LIKE %s OR item LIKE %s
                    ORDER BY custody_date DESC
                """
                params = (f"%{search_query}%", f"%{search_query}%", f"%{search_query}%")
                cursor.execute(sql, params)
                
                # هنا يستمر بقية كود العرض الخاص بك (Fetchall وعرض الجدول)
                # ...

      
  
                rows = cursor.fetchall()
                conn.close()

                if rows:
                    df_search = pd.DataFrame(rows)
                    
                    # --- زر تصدير إكسل (12 مسافة) ---
                    col_search, col_excel = st.columns([3, 1])
                    with col_excel:
                        import io
                        output = io.BytesIO()
                        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
                            df_search.to_excel(writer, index=False, sheet_name='Custody_Report')
                        
                        st.download_button(
                            label=t("📥 Export to Excel", "📥 تصدير إلى إكسل"),
                            data=output.getvalue(),
                            file_name=f"Custody_Search_{datetime.now().strftime('%Y%m%d')}.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            width='stretch'
                        )

                    # --- عرض النتائج بالتفصيل (12 مسافة) ---
                    for row in rows:
                        label = f"{row['status_display']} | {row['custody_date']} | {row['recipient']} -> {row['item']}"
                        
                        with st.expander(label):
                            c1, c2, c3 = st.columns(3)
                            with c1:
                                st.write(f"**{t('Doc No', 'رقم السند')}:** {row['doc_no']}")
                                st.write(f"**{t('National ID', 'رقم الهوية')}:** {row['national_id']}")
                            with c2:
                                st.write(f"**{t('Item', 'المعدة/الجهاز')}:** {row['item']}")
                                st.write(f"**{t('Qty', 'الكمية')}:** {row['qty']}")
                            with c3:
                                st.write(f"**{t('Project', 'المشروع')}:** {row['project']}")
                                st.write(f"**{t('Type', 'النوع')}:** {row['move_type']}")
                else:
                    st.info(t("No records found", "لا توجد سجلات تطابق بحثك"))
                    
            except Exception as e:
                st.error(f"Search Error: {e}")

        # ------------------- التبويب الثالث: جرد صافي العهدة (4 مسافات) -------------------
        # ------------------- التبويب الثالث: جرد صافي العهدة (إزاحة 8 مسافات) -------------------
        with tab_report:
            st.subheader(t("📊 Net Custody Report", "📊 تقرير صافي العهدة الحالية"))
            
            try:
                conn = get_db_connection()
                # استعلام ذكي يحسب الصافي (12 مسافة)
                query = """
                    SELECT 
                        recipient AS 'المستلم',
                        national_id AS 'رقم الهوية',
                        item AS 'المعدة/الجهاز',
                        project AS 'المشروع',
                        SUM(CASE WHEN move_type = 'OUT' THEN qty ELSE 0 END) - 
                        SUM(CASE WHEN move_type = 'IN' THEN qty ELSE 0 END) AS 'الرصيد الحالي'
                    FROM equipment_custody
                    GROUP BY recipient, national_id, item, project
                    HAVING `الرصيد الحالي` > 0
                """
                df_report = pd.read_sql(query, conn)
                conn.close()

                if not df_report.empty:
                    # زر تصدير التقرير الصافي إلى Excel (12 مسافة)
                    import io
                    output = io.BytesIO()
                    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
                        df_report.to_excel(writer, index=False, sheet_name='Net_Custody')
                    
                    st.download_button(
                        label=t("📥 Export Net Custody to Excel", "📥 تصدير جرد العهدة إلى إكسل"),
                        data=output.getvalue(),
                        file_name=f"Net_Custody_Report_{datetime.now().strftime('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        width='stretch'
                    )

                    # عرض الجدول بشكل أنيق (12 مسافة)
                    st.dataframe(df_report, width='stretch')
                    
                    st.info(t("Note: This table shows only items currently with the employees.", 
                              "ملاحظة: هذا الجدول يظهر فقط المواد الموجودة في ذمة الموظفين حالياً."))
                else:
                    st.warning(t("No active custody found.", "لا توجد عهد نشطة حالياً (تم إرجاع الكل أو لم يتم التسجيل بعد)."))
                    
            except Exception as e:
                st.error(f"Report Error: {e}")

        # ------------------- التبويب الرابع: التنبيهات (إزاحة 8 مسافات) -------------------
        with tab_alerts:
            st.subheader(t("⚠️ Late Returns", "⚠️ عهد متأخرة (>30 يوم)"))
            try:
                conn = get_db_connection()
                if conn:
                    cursor = conn.cursor(dictionary=True)
                    # استعلام لجلب العهد التي خرجت ولم تعد وتجاوزت 30 يوماً (12 مسافة)
                    cursor.execute("""
                        SELECT 
                            recipient AS 'المستلم', 
                            item AS 'المعدة', 
                            custody_date AS 'تاريخ الاستلام', 
                            DATEDIFF(CURDATE(), custody_date) AS 'أيام التأخير'
                        FROM equipment_custody 
                        WHERE move_type = 'OUT' 
                        AND (recipient, item) NOT IN (
                            SELECT recipient, item FROM equipment_custody WHERE move_type = 'IN'
                        )
                        AND DATEDIFF(CURDATE(), custody_date) > 30
                    """)
                    late_rows = cursor.fetchall()
                    conn.close()
                    
                    if late_rows:
                        # عرض النتائج في جدول (12 مسافة)
                        st.table(pd.DataFrame(late_rows))
                    else:
                        st.success(t("No late items found.", "لا يوجد متأخرات حالياً."))
            except Exception as e:
                # معالجة الخطأ في حال وجود مشكلة في قاعدة البيانات
                st.error(f"Alerts Error: {e}")
# =========================================================
# 📄 دالة توليد سند العهدة PDF (التعهد القانوني + إصلاح العلامة المائية)
# =========================================================

# =========================================================
# 🔹 إضافة كود الـ CSS في نهاية الملف لإخفاء أدوات المطورين وزر Fork
# =========================================================
# =========================================================
# =========================================================
# 🔹 حيلة الشريط المطور لحجب شريط الاستيراد وبطاقة التعريف نهائياً
# =========================================================
hide_streamlit_style = """
            <style>
            #MainMenu {visibility: hidden;}
            footer {visibility: hidden;}
            header {visibility: hidden;}
            .stAppDeployButton {display:none !important;}
            [data-testid="stStatusWidget"] {visibility: hidden;}
            
            /* تعديل شريط الحجب السفلي ليتطابق مع تدرج الألوان الفيروزية لمتجرك */
            .stApp::after {
                content: "";
                position: fixed;
                bottom: 0;
                left: 0;
                width: 100%;
                height: 5px; /* ارتفاع كافٍ لتغطية الشريط الأبيض بالكامل */
                background: linear-gradient(to right, #0e5e60, #094749); /* تدرج لوني فيروزي مطابق تماماً لخلفية الواجهة */
                z-index: 555555 !important; /* رفعه لأعلى طبقة ليحجب الشريط الأبيض والبطاقة النبثقة */
                pointer-events: none; /* يمنع التداخل مع أزرار متجرك */
                border-top: 1px solid rgba(255,255,255,0.05);
            }
            </style>
            """
st.markdown(hide_streamlit_style, unsafe_allow_html=True)

