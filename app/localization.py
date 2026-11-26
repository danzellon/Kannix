"""Dependency-free server-side localization for KAANIX Cloud HTML."""
import re

AR={"Overview":"نظرة عامة","Sell / POS":"البيع / نقطة البيع","Sales":"المبيعات","Products":"المنتجات","Categories":"الفئات","Customers":"العملاء","Vendors":"الموردون","Purchases":"المشتريات","Reports":"التقارير","Expenses":"المصروفات","Stock":"المخزون","Stock History":"سجل المخزون","Inventory Audit":"تدقيق المخزون","Appearance":"المظهر","Administration":"الإدارة","Settings":"الإعدادات","Branches":"الفروع","Cloud Users":"مستخدمو السحابة","Sync Devices / Terminals":"أجهزة المزامنة / المحطات","Sync Devices":"أجهزة المزامنة","Sync Events":"أحداث المزامنة","Activity Logs":"سجلات النشاط","System Information":"معلومات النظام","Data Import / Migration":"استيراد / ترحيل البيانات","Log out":"تسجيل الخروج","Search":"بحث","Filter":"تصفية","Save":"حفظ","Cancel":"إلغاء","Create":"إنشاء","Edit":"تعديل","Remove":"إزالة","Upload":"رفع","Replace":"استبدال","Download":"تنزيل","Print":"طباعة","Receipt":"إيصال","Invoice":"فاتورة","Date":"التاريخ","Cashier":"أمين الصندوق","Customer":"العميل","Payment":"الدفع","Item":"الصنف","Quantity":"الكمية","Amount":"المبلغ","Subtotal":"المجموع الفرعي","Discount":"الخصم","Total":"الإجمالي","Complete sale":"إتمام البيع","Current Bill":"الفاتورة الحالية","Dark Mode":"الوضع الداكن","Light Mode":"الوضع الفاتح","Primary color":"اللون الأساسي","English":"الإنجليزية","Arabic":"العربية","Language":"اللغة","Business":"النشاط التجاري","Business Settings":"إعدادات النشاط","POS Settings":"إعدادات نقطة البيع","Receipt / Invoice":"الإيصال / الفاتورة","Inventory":"المخزون","Customers & Credit":"العملاء والائتمان","Purchases & Vendors":"المشتريات والموردون","All Settings":"كل الإعدادات","No records found.":"لا توجد سجلات.","Previous":"السابق","Next":"التالي","Name":"الاسم","Phone":"الهاتف","Address":"العنوان","Branch":"الفرع","Status":"الحالة","Actions":"الإجراءات","Active":"نشط","Inactive":"غير نشط","Thank you for shopping with us.":"شكراً لتسوقكم معنا.","Print 80mm receipt":"طباعة إيصال 80 مم","Walk-in Customer":"عميل نقدي","Import history":"سجل الاستيراد","Preview":"معاينة","Apply import":"تنفيذ الاستيراد","Valid":"صالح","Warnings":"تحذيرات","Errors":"أخطاء"}

AR.update({
"Barcode":"الباركود","Warehouses":"المستودعات","Vouchers":"القسائم","Stock Transfer":"تحويل المخزون",
"Cloud Settings":"إعدادات السحابة","Theme Mode":"نمط المظهر","Theme mode":"نمط المظهر","Primary Color":"اللون الأساسي","Primary color":"اللون الأساسي",
"Purple":"بنفسجي","Blue":"أزرق","Green":"أخضر","Left-to-right":"من اليسار إلى اليمين","Right-to-left":"من اليمين إلى اليسار",
"Selected":"محدد","Save Appearance":"حفظ المظهر","Save appearance":"حفظ المظهر","Sign in":"تسجيل الدخول",
"Email or username":"البريد الإلكتروني أو اسم المستخدم","Password":"كلمة المرور","Show password":"إظهار كلمة المرور","Hide password":"إخفاء كلمة المرور",
"Cart":"السلة","Clear cart":"تفريغ السلة","Cart is empty":"السلة فارغة","Scan barcode":"مسح الباركود",
"Scan or type barcode and press Enter":"امسح الباركود أو اكتبه ثم اضغط إدخال","Scanner ready":"الماسح جاهز",
"Search product name or barcode":"ابحث باسم المنتج أو الباركود","All":"الكل","Loading products…":"جارٍ تحميل المنتجات…",
"Page":"صفحة","Find Customer":"البحث عن عميل","Name or mobile":"الاسم أو رقم الجوال","Quick add customer":"إضافة عميل سريعاً",
"Notes":"ملاحظات","Optional sale note":"ملاحظة اختيارية للبيع","None":"بدون","Fixed":"مبلغ ثابت","Percent":"نسبة مئوية",
"Payment method":"طريقة الدفع","Cash":"نقداً","Online":"إلكتروني","Credit / Udhar":"آجل","Cheque":"شيك",
"Grand total":"الإجمالي النهائي","Processing…":"جارٍ المعالجة…","Sale completed":"تمت عملية البيع","No products found":"لا توجد منتجات",
"Product":"المنتج","Add Product":"إضافة منتج","Edit Product":"تعديل المنتج","Product Image":"صورة المنتج","Choose Image":"اختيار صورة",
"Product Name":"اسم المنتج","Selling Price":"سعر البيع","Purchase / Cost Price":"سعر الشراء / التكلفة","Opening Stock Quantity":"كمية المخزون الافتتاحي",
"New Category":"فئة جديدة","Create Category":"إنشاء فئة","Search Product":"البحث عن منتج","Voucher Types":"أنواع القسائم",
"Voucher Issue":"إصدار القسائم","Voucher Batch Details":"تفاصيل دفعة القسائم","Print Whole Batch":"طباعة الدفعة كاملة",
"Return / Refund":"مرتجع / استرداد","Line items":"بنود الفاتورة","Price / amount":"السعر / المبلغ","Print Receipt":"طباعة الإيصال",
"Send WhatsApp":"إرسال عبر واتساب","Close":"إغلاق","Showing":"عرض","Rows":"الصفوف","of":"من",
"Light Mode":"الوضع الفاتح","Dark Mode":"الوضع الداكن","Deep navy surfaces with lavender highlights":"واجهة داكنة مريحة بتباين واضح",
"Bright retail workspace with soft lavender":"واجهة بيع فاتحة وواضحة","Choose a safe, high-contrast theme for this Cloud user.":"اختر مظهراً واضحاً وعالي التباين لهذا المستخدم.",
"Build a multi-product thermal label batch.":"جهّز دفعة ملصقات حرارية لعدة منتجات.","Selling Price":"سعر البيع","Profile name":"اسم ملف الطباعة",
"Save Profile as company default":"حفظ ملف الطباعة كإعداد افتراضي للشركة","Preview / Print Labels":"معاينة / طباعة الملصقات",
"Source Warehouse":"المستودع المصدر","Destination Warehouse":"المستودع الوجهة","Reason":"السبب","Available":"المتاح",
"Save Draft":"حفظ كمسودة","Record Purchase":"تسجيل المشتريات","Purchase Bills":"فواتير المشتريات","New Purchase":"مشتريات جديدة"
,
"Save Purchase":"حفظ المشتريات","Purchase Bill":"فاتورة مشتريات","Record Purchase":"تسجيل المشتريات","Price":"السعر","Remove line":"حذف البند",
"Automatically Send Sale Receipt On Whatsapp":"إرسال إيصال البيع تلقائياً عبر واتساب","Whatsapp Auto Send":"إرسال واتساب تلقائياً",
"WhatsApp integration":"تكامل واتساب","Provider":"مزود الخدمة","Configured":"مهيأ","Not configured":"غير مهيأ",
"Items":"الأصناف","Add Line":"إضافة بند","Purchase rate":"سعر الشراء","Supplier Reference":"مرجع المورد","Immediate Amount Paid":"المبلغ المدفوع فوراً",
"Receive Into Warehouse":"الاستلام في المستودع","Payment Method":"طريقة الدفع","Draft":"مسودة","Posted":"مرحّل","Failed":"فشل","Print Whole Batch":"طباعة الدفعة كاملة"
})

def translate(value,language="en"):
    if language!="ar" or value is None:return value
    text=str(value);trim=text.strip();translated=AR.get(trim)
    if translated:return text.replace(trim,translated)
    # Longer UI sentences and server errors often contain a known label rather
    # than equalling it. Replace longest phrases first without touching markup.
    for source,target in sorted(AR.items(),key=lambda item:len(item[0]),reverse=True):
        if len(source)>=4:text=text.replace(source,target)
    return text

def localize_html(value,language):
    if language!="ar":return value
    value=re.sub(r">([^<>]+)<",lambda m:">"+translate(m.group(1),language)+"<",value)
    for attr in ("placeholder","title","aria-label"):
        value=re.sub(fr'({attr}=")([^\"]+)(")',lambda m:m.group(1)+translate(m.group(2),language)+m.group(3),value)
    return value
