"""
02b_preprocessing.py - تجهيز (preprocessing) داتا أبو ستة قبل التحليل
=====================================================================
بيكمّل 02_eda.py. الفكرة: 02_eda.py بيحلل، والملف ده بيجهّز الداتا بحيث التحليل يطلع أرقام أصدق.

تشغيل:   python 02b_preprocessing.py  path/to/backup.json  [مجلد_الخرج]

المخرجات (كلها CSV بترميز utf-8-sig عشان Excel يفتح العربي):
  invoices_clean.csv        الفواتير + أعلامها (flags) من غير حذف أي حاجة
  items_clean.csv           البنود + وحدة/مقاس + أعلام
  entity_map.csv            خريطة توحيد المستوردين (مين اتدمج مع مين)
  party_balances.csv        رصيد كل طرف بعد ما الـ ledger يدخل الحساب
  expenses_clean.csv        المصاريف بتاريخها الحقيقي
  probable_duplicates.csv   فواتير مشتبه فيها كتكرار (للمراجعة مع صاحب الشغل)
  family_price_spread.csv   فئات اسمها واحد وأسعارها بتتفاوت جداً
  rfm_segments.csv          شرائح العملاء (كل نوع لوحده)
  comparison_before_after.csv  مقارنة قبل/بعد توحيد المستوردين
  quality_report.txt        نفس اللي بيتطبع على الشاشة

مبدأ ثابت في الملف كله: مفيش حذف. أي حاجة مشبوهة بتتعلّم بعمود (flag) والقرار بيتاخد في التحليل،
عشان أي رقم نقدر نرجّعه للمصدر ونعيد الحساب لو صاحب الشغل قال إن الافتراض غلط.
"""
import os, re, sys, glob, json
import numpy as np, pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import silhouette_score, adjusted_rand_score

JSON = sys.argv[1] if len(sys.argv) > 1 else glob.glob('AboSetta*.json')[0]
OUT = sys.argv[2] if len(sys.argv) > 2 else 'clean_out'
os.makedirs(OUT, exist_ok=True)

# ----------------------------- إعدادات (غيّرها هنا بس) -----------------------------
MERGE_IMPORTERS = True      # دمج المستوردين اللي أسماءهم 4 صيغ. افتراض لازم صاحب الشغل يأكده (شوف الخطوة 1)
DROP_PROBABLE_DUPS = False  # False = نعلّم التكرار المشتبه فيه من غير ما نشيله. نشيله بس بعد تأكيد صاحب الشغل
DUP_WINDOW_MIN = 5          # فاتورتين لنفس الطرف/اليوم/المبلغ في خلال 5 دقايق = مشتبه فيهم
LATE_ENTRY_DAYS = 7         # فاتورة اتدخلت بعد تاريخها بأكتر من 7 أيام = إدخال متأخر
MIN_N_FOR_KMEANS = 30       # أقل عدد نقاط نقبل عنده K-means. تحت كده بنستخدم قواعد RFM بس
STABILITY_OK = 0.75         # حد بنختاره إحنا (مش معيار رسمي): متوسط ARI تحته = الشرائح غير مستقرة

LOG = []
def log(*a):
    s = ' '.join(str(x) for x in a); print(s); LOG.append(s)
def save(df, name):
    df.to_csv(os.path.join(OUT, name), index=False, encoding='utf-8-sig')

def norm(s):
    """نفس دالة 02_eda.py: توحيد الإملاء عشان 'جالون' و'جالون ' و'جالونة' ميبقوش أسماء مختلفة."""
    s = str(s).strip().lower()
    s = re.sub('[\u064b-\u0652\u0640]', '', s)
    s = re.sub('[أإآ]', 'ا', s); s = s.replace('ى', 'ي').replace('ة', 'ه')
    return re.sub(r'\s+', ' ', s)

# ================================ 0) تحميل ================================
S = json.load(open(JSON, encoding='utf-8'))['stores']
branches = {b['id']: b['name'] for b in S['branches']}

# ليه نحول التوقيت لتوقيت القاهرة؟ createdAt متخزن UTC. لو قارناه بتاريخ الفاتورة (تاريخ محلي)
# فاتورة اتدخلت 12:30 بعد نص الليل بتوقيت القاهرة هتبان إنها اتدخلت "قبل" تاريخها.
try:
    pd.Timestamp('2026-12-01', tz='UTC').tz_convert('Africa/Cairo'); CAIRO = 'Africa/Cairo'
except Exception:
    CAIRO = None
def to_cairo(ts):
    return ts.dt.tz_convert(CAIRO) if CAIRO else ts + pd.Timedelta(hours=2)

rows = []; item_rows = []
for i in S['invoices']:
    paid = sum(p['amount'] for p in i['payments'])
    rows.append(dict(
        invoice_id=i['id'], number=i['number'],
        invoice_date=pd.to_datetime((i.get('invoiceDate') or i['date'])[:10]),
        created=pd.to_datetime(i['createdAt'], utc=True),
        party_type=i['accountPartyType'], party_id=i['accountPartyId'],
        party_name=i.get('customerName') or i.get('supplierName') or '',
        branch=branches.get(i['branchId'], 'غير محدد'), branch_known=bool(i['branchId']),
        entered_by=i.get('salesName', ''), sales_id=i.get('salesId', ''),
        subtotal=i['subtotal'], discount=i['discount'], shipping=i.get('shippingCost', 0) or 0,
        total=i['total'], status=i['status'], is_amount_only=bool(i.get('amountOnly')),
        paid=paid, n_items=len(i['items']), n_pay=len(i['payments']), edited=bool(i['versions']),
        items_sum=sum(x['lineTotal'] for x in i['items']),
        sig=tuple(sorted((norm(x['name']), x['qty'], x['unitPrice']) for x in i['items']))))
    for k, x in enumerate(i['items']):
        item_rows.append(dict(invoice_id=i['id'], line=k, name=x['name'], qty=x['qty'], price=x['unitPrice'],
                              total=x['lineTotal'], cost=x['costPrice']))
inv = pd.DataFrame(rows); items = pd.DataFrame(item_rows)
inv['created_cairo'] = to_cairo(inv.created)
log('=== 0. تحميل ===')
log('فواتير', len(inv), '| بنود', len(items), '| ملغية', int((inv.status == 'cancelled').sum()))

# ================================ 1) توحيد المستوردين ================================
# المشكلة: 76 مستورد = 19 مجموعة × 4 أسماء بنفس النمط بالظبط (شركة/مؤسسة/مجموعة/مركز + اسم + لاحقة).
# لو اتعاملوا كـ 76 مشتري منفصلين: التركّز في المبيعات بيطلع أقل من الحقيقي، وأي RFM بيتوزع على كيانات وهمية.
# التحذير: الأسماء في الملف مولّدة (اسم الملف فيه Fictional_Names)، فمش مؤكد إنهم نفس الكيان الحقيقي.
# عشان كده الدمج بيتحكم فيه MERGE_IMPORTERS والمقارنة قبل/بعد في آخر الملف.
PREFIX = r'^(شركة|مؤسسة|مجموعة|مركز)\s+'
SUFFIXES = ['للاستيراد والتجارة', 'للتجارة الدولية', 'للاستيراد والتوزيع', 'للواردات التجارية']
def importer_group(name):
    n = re.sub(PREFIX, '', str(name).strip())
    for s in SUFFIXES:                      # بنقطع اللاحقة المعروفة بس، مش أي ' ل' (عشان متقطعش اسم أصلي فيه ل)
        if n.endswith(' ' + s):
            return norm(n[:-len(s) - 1].strip())
    return None                             # مفيش نمط = نسيبه لوحده، مش نخمّن

sup = pd.DataFrame(S['suppliers'])
sup['group'] = [importer_group(n) if t == 'importer' else None for n, t in zip(sup.name, sup.type)]
sup['entity_merged'] = np.where(sup.group.notna(), 'IMP:' + sup.group.fillna(''), sup.id)
cust = pd.DataFrame(S['customers'])
ent = pd.concat([
    pd.DataFrame(dict(party_id=cust.id, party_name=cust.name, party_type='customer', group=None, entity_merged=cust.id)),
    pd.DataFrame(dict(party_id=sup.id, party_name=sup.name, party_type=sup.type, group=sup.group, entity_merged=sup.entity_merged))],
    ignore_index=True)
save(ent, 'entity_map.csv')
imp = sup[sup.type == 'importer']
log('\n=== 1. توحيد المستوردين ===')
log('مستوردين', len(imp), '| اتجمّعوا في', imp.group.nunique(), 'مجموعة | مفيش نمط واضح ليهم:', int(imp.group.isna().sum()))
log('أحجام المجموعات:', imp.group.value_counts().value_counts().to_dict(), '(لو كلها 4 = النمط متسق)')
pid2merged = dict(zip(ent.party_id, ent.entity_merged))
inv['entity_raw'] = inv.party_id
inv['entity_merged'] = inv.party_id.map(pid2merged).fillna(inv.party_id)
ENT = 'entity_merged' if MERGE_IMPORTERS else 'entity_raw'
log('العمود المستخدم في التحليل:', ENT)

# ================================ 2) فحص الفواتير + تواريخ + تكرار ================================
# ليه الفحوصات دي؟ عشان نتأكد إن الأرقام نفسها سليمة قبل ما نبني عليها.
inv['chk_items_vs_subtotal'] = (~inv.is_amount_only) & (inv.n_items > 0) & ((inv.items_sum - inv.subtotal).abs() > 0.01)
inv['chk_total'] = (inv.subtotal - inv.discount + inv.shipping - inv.total).abs() > 0.01
log('\n=== 2. فحوصات سلامة ===')
log('بنود ≠ subtotal:', int(inv.chk_items_vs_subtotal.sum()), '| subtotal-خصم+شحن ≠ total:', int(inv.chk_total.sum()), '(المتوقع 0 و 0)')

# التواريخ: تاريخ الفاتورة (invoice_date) ≠ تاريخ إدخالها. بنعلّم الاتنين بدل ما نختار واحد.
inv['entry_date'] = inv.created_cairo.dt.tz_localize(None).dt.normalize()
inv['lag_days'] = (inv.entry_date - inv.invoice_date).dt.days
first_entry = inv.entry_date.min()
inv['late_entry'] = inv.lag_days > LATE_ENTRY_DAYS
# backfill = فاتورة تاريخها قبل أول يوم إدخال في النظام يعني اتدخلت بأثر رجعي. دي بتشوّه الترند
# (أكتوبر فيه 22 فاتورة لمشتريين اتنين بس) فبنعلّمها ونستبعدها من التحليل الزمني بس، مش من الإجماليات.
inv['backfill'] = inv.invoice_date < first_entry
log('أول يوم إدخال:', first_entry.date(), '| backfill:', int(inv.backfill.sum()), '| إدخال متأخر >', LATE_ENTRY_DAYS, 'أيام:', int(inv.late_entry.sum()),
    '| lag سالب:', int((inv.lag_days < 0).sum()))

# التكرار: نفس الطرف + نفس تاريخ الفاتورة + نفس المبلغ، واتسجلت قريب من بعض. ممكن تكون بيعتين حقيقيتين
# (فبنعلّم وبنسيب القرار لصاحب الشغل). التعليم الصارم لازم البنود تتطابق كمان.
live = inv[inv.status != 'cancelled'].sort_values('created')
g = live.groupby(['party_id', 'invoice_date', 'total'])
live = live.assign(gap_min=g.created.diff().dt.total_seconds() / 60,
                   same_items=g.sig.transform(lambda s: s == s.shift()))
loose = (live.gap_min <= DUP_WINDOW_MIN)
strict = loose & (live.same_items | live.is_amount_only)
dups = live[loose].copy(); dups['strict'] = strict[loose]
inv['probable_dup'] = inv.invoice_id.isin(live.invoice_id[strict])
log('تكرار مشتبه فيه (نفس الطرف/اليوم/المبلغ خلال', DUP_WINDOW_MIN, 'دقايق): مرن', int(loose.sum()), '| صارم (بنود متطابقة)', int(strict.sum()),
    '| قيمة الصارم', round(float(live.total[strict].sum())))
save(dups[['invoice_id', 'number', 'party_name', 'invoice_date', 'created_cairo', 'total', 'gap_min', 'strict']], 'probable_duplicates.csv')

inv['valid'] = (inv.status != 'cancelled') & ~(inv.probable_dup & DROP_PROBABLE_DUPS)
inv['in_trend'] = inv.valid & ~inv.backfill
V = inv[inv.valid].copy()
log('فواتير صالحة للتحليل:', len(V), '| إيراد:', round(float(V.total.sum())))

# ================================ 3) الـ ledger والأرصدة الحقيقية ================================
# المشكلة: unpaid في 02_eda.py = إجمالي الفاتورة − دفعات الفاتورة نفسها بس. ده بيتجاهل التحصيل "على الحساب"
# (بيتسجل في الـ ledger مش على فاتورة) والرصيد السابق. فالمديونية بتطلع غلط في الاتجاهين.
# افتراض الإشارة (اتكتب في الـ SQL من مراجعة الداتا، مش من توثيق البرنامج): للمستورد الموجب = مديون لينا.
led = pd.DataFrame(S['ledger'])
led['entity'] = led.partyId.map(pid2merged if MERGE_IMPORTERS else {k: k for k in pid2merged}).fillna(led.partyId)
V = V.assign(due=V.total - V.paid)           # بدون clip: دفعة زيادة = رصيد دائن، لازم يتخصم من الباقي
by_inv = V.groupby(ENT).agg(party_type=('party_type', 'first'), invoice_due=('due', 'sum'),
                            invoice_only_unpaid=('due', lambda s: s.clip(lower=0).sum()))
led_imp = led[led.partyType == 'importer']
by_led = led_imp.groupby('entity').agg(ledger_net=('amount', 'sum'),
                                       opening=('amount', lambda s: s[led_imp.loc[s.index, 'kind'] == 'manual_balance'].sum()))
bal = by_inv.join(by_led, how='outer').fillna({'ledger_net': 0, 'opening': 0, 'invoice_due': 0, 'invoice_only_unpaid': 0})
bal['party_type'] = bal.party_type.fillna('importer')
bal['net_receivable'] = bal.invoice_due + bal.ledger_net        # موجب = الطرف مديون للمحل
bal.index.name = 'entity'
bal = bal.reset_index()
save(bal, 'party_balances.csv')
imp_b = bal[bal.party_type == 'importer']
log('\n=== 3. الأرصدة (المستوردين) ===')
log('طريقة 02_eda.py (فواتير بس):', round(float(imp_b.invoice_only_unpaid.sum())),
    '| صافي الـ ledger:', round(float(imp_b.ledger_net.sum())),
    '| الرصيد الحقيقي (فواتير + ledger):', round(float(imp_b.net_receivable.sum())))
log('تنبيه: الإشارة افتراض. لازم صاحب الشغل يأكد إن الموجب = المستورد مديون للمحل.')

# ================================ 4) البنود: وحدات/مقاسات + فروق الأسعار ================================
# المشكلة: الكاشير بيكتب الفئة ("لولي") مش المنتج، والوحدة مخلوطة (متر/علبة/كيس). جمع qty على الفئة بيبقى بلا معنى،
# والتكلفة في الكتالوج بوحدة الشراء بينما البيع بالقطعة (حتى المطابقة التامة بتدي سعر/تكلفة وسيطه 0.62).
# ملقيناش داتا نحوّل بيها الوحدات، فبنعمل 3 حاجات: نستخرج الوحدة من الاسم، نعلّم البنود، ونقيس فين التفاوت كبير.
items = items.merge(inv[['invoice_id', 'valid', 'in_trend', 'invoice_date', 'entity_raw', 'entity_merged']], on='invoice_id')
items['key'] = items.name.map(norm)
JUNK = {'الاجمالي', 'اجمالي', 'المجموع', 'اجمالى'}
items['is_junk'] = items.key.isin(JUNK)                          # "الاجمالي" مكتوب كصنف (10,000 ج): مش صنف
items['short_name'] = items.name.str.strip().str.len() <= 2      # اسم حرفين أو أقل: مش بيتفسّر
items['is_combo'] = items.key.str.contains(r'\+')                # بند فيه أكتر من صنف
UNIT_MAP = {'م': 'متر', 'متر': 'متر', 'سم': 'سم', 'ملي': 'ملي', 'مم': 'ملي', 'كيلو': 'كيلو', 'كجم': 'كيلو', 'جرام': 'جرام', 'جم': 'جرام',
            'لتر': 'لتر', 'دسته': 'دسته', 'دست': 'دسته', 'شكاره': 'شكارة', 'كيس': 'كيس', 'علبه': 'علبة', 'عدد': 'عدد', 'حبه': 'حبة'}
UNIT_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(' + '|'.join(sorted(UNIT_MAP, key=len, reverse=True)) + r')\b')
def unit_of(k):
    m = UNIT_RE.search(k)
    return (float(m.group(1)), UNIT_MAP[m.group(2)]) if m else (np.nan, None)
tmp = items.key.map(unit_of)
items['size_hint'] = [t[0] for t in tmp]; items['unit_hint'] = [t[1] for t in tmp]
items['family'] = items.key.str.split(' ').str[0]                # تقريب خام (أول كلمة). التجميع الحقيقي = خطوة الـ embeddings
I = items[items.valid & ~items.is_junk & ~items.short_name]
log('\n=== 4. البنود ===')
log('بنود:', len(items), '| "الاجمالي":', int(items.is_junk.sum()), '| اسم قصير:', int(items.short_name.sum()), '| مركّبة (+):', int(items.is_combo.sum()),
    '| فيها وحدة/مقاس في الاسم:', int(items.unit_hint.notna().sum()))
sp = I[I.price > 0].groupby('family').agg(lines=('price', 'size'), revenue=('total', 'sum'), p10=('price', lambda s: s.quantile(.1)),
                                          p90=('price', lambda s: s.quantile(.9)), distinct_names=('key', 'nunique'))
sp['p90_over_p10'] = (sp.p90 / sp.p10).round(1)
sp['mixed'] = (sp.lines >= 8) & (sp.p90_over_p10 >= 10)
sp = sp.sort_values('revenue', ascending=False)
save(sp.reset_index(), 'family_price_spread.csv')
log('فئات (>=8 بنود) سعرها يتفاوت 10 أضعاف أو أكتر (غالباً بتخبّي منتجات/وحدات مختلفة):', int(sp.mixed.sum()), '| نصيبها من إيراد البنود:',
    f'{sp[sp.mixed].revenue.sum() / sp.revenue.sum():.0%}')
save(items.drop(columns=['entity_raw', 'entity_merged']), 'items_clean.csv')

# ================================ 5) المصاريف: التاريخ الحقيقي ================================
# المشكلة: كل 57 مصروف مكتوب تاريخه الفعلي جوه خانة reason (مثلاً "مصروف يوم 22/10") بينما createdAt هو يوم الإدخال
# (اتسجل 3/11). أي تحليل زمني للمصاريف بـ createdAt بيحط المصروف في يوم غلط.
exp = pd.DataFrame(S['expenses'])
exp['entry_date'] = to_cairo(pd.to_datetime(exp.createdAt, utc=True)).dt.tz_localize(None).dt.normalize()
def parse_date(reason, entry):
    m = re.search(r'(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?', str(reason))
    if not m: return pd.NaT, 'fallback_entry_date'
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    y = entry.year if y is None else (int(y) + 2000 if len(y) == 2 else int(y))
    try: return pd.Timestamp(y, mo, d), 'parsed_from_reason'
    except ValueError: return pd.NaT, 'fallback_entry_date'
pr = [parse_date(r, e) for r, e in zip(exp.reason, exp.entry_date)]
exp['expense_date'] = [p[0] for p in pr]; exp['date_source'] = [p[1] for p in pr]
exp['expense_date'] = exp.expense_date.fillna(exp.entry_date)
exp['lag_days'] = (exp.entry_date - exp.expense_date).dt.days
exp['date_after_entry'] = exp.expense_date > exp.entry_date       # تاريخ مستقبلي = غالباً غلطة كتابة، يتراجع
save(exp[['id', 'amount', 'paymentMethod', 'reason', 'expense_date', 'entry_date', 'lag_days', 'date_source', 'date_after_entry']], 'expenses_clean.csv')
log('\n=== 5. المصاريف ===')
log('اتقرى تاريخها من النص:', int((exp.date_source == 'parsed_from_reason').sum()), 'من', len(exp), '| اتسجلوا متأخر عن تاريخهم:', int((exp.lag_days > 0).sum()),
    '(لحد', int(exp.lag_days.max()), 'يوم) | تاريخ مستقبلي:', int(exp.date_after_entry.sum()))

# ================================ 6) الشرائح (RFM) لكل نوع لوحده ================================
# المشكلة: 02_eda.py كان بيعمل K-means على كل المشترين مع بعض، فطلعت الشرائح أغلبها = نوع المشتري (قطاعي ولا مستورد).
# الحل: كل نوع لوحده. وK-means بس لو النقاط كفاية (MIN_N_FOR_KMEANS) ومعاه اختبار استقرار؛ غير كده قواعد RFM.
ref = V.invoice_date.max() + pd.Timedelta(days=1)
buy = V.groupby(ENT).agg(party_type=('party_type', 'first'), name=('party_name', 'first'), frequency=('total', 'size'),
                         monetary=('total', 'sum'), first=('invoice_date', 'min'), last=('invoice_date', 'max')).reset_index()
buy['recency'] = (ref - buy['last']).dt.days
def tert(s, high_good=True):
    r = s.rank(method='first', ascending=high_good)
    return pd.qcut(r, 3, labels=[1, 2, 3]).astype(int)
def stability(X, k, reps=30, seed=42):
    base = KMeans(k, n_init=20, random_state=seed).fit(X).labels_
    rng = np.random.RandomState(seed); a = []
    for _ in range(reps):
        idx = rng.choice(len(X), len(X), replace=True)
        km = KMeans(k, n_init=10, random_state=int(rng.randint(1_000_000))).fit(X[idx])
        a.append(adjusted_rand_score(base, km.predict(X)))
    return float(np.mean(a))
buy['rfm_score'] = np.nan; buy['cluster'] = np.nan
log('\n=== 6. الشرائح ===')
for pt in ['customer', 'importer']:
    m = buy.party_type == pt; b = buy[m]
    if len(b) < 9: log(pt, ': عدد قليل جداً (', len(b), ')'); continue
    buy.loc[m, 'rfm_score'] = tert(b.recency, False) + tert(b.frequency) + tert(b.monetary)
    if len(b) >= MIN_N_FOR_KMEANS:
        X = StandardScaler().fit_transform(np.log1p(b[['recency', 'frequency', 'monetary']].values))
        best = max(range(2, 5), key=lambda k: silhouette_score(X, KMeans(k, n_init=20, random_state=42).fit_predict(X)))
        lab = KMeans(best, n_init=20, random_state=42).fit_predict(X)
        sil = silhouette_score(X, lab); st = stability(X, best)
        buy.loc[m, 'cluster'] = lab
        log(pt, f': n={len(b)} | k={best} | silhouette={sil:.2f} | استقرار (ARI)={st:.2f} ->', 'مستقرة' if st >= STABILITY_OK else 'غير مستقرة: استكشاف بس')
    else:
        log(pt, f': n={len(b)} < {MIN_N_FOR_KMEANS}: مفيش K-means (قليلة)، اتعمل rfm_score بقواعد بس')
save(buy, 'rfm_segments.csv')

# ================================ مقارنة قبل/بعد توحيد المستوردين ================================
def conc(df, col):
    s = df.groupby(col).total.sum().sort_values(ascending=False); sh = s / s.sum()
    imp_s = df[df.party_type == 'importer'].groupby(col).total.sum().sort_values(ascending=False)
    return dict(buyers=len(s), importer_entities=len(imp_s), top1_share=sh.iloc[0], top3_share=sh.iloc[:3].sum(), top10_share=sh.iloc[:10].sum(),
                hhi=(sh ** 2).sum(), top_importer_share_of_importer_sales=imp_s.iloc[0] / imp_s.sum(),
                repeat_buyers=int((df.groupby(col).size() >= 2).sum()))
cmp_ = pd.DataFrame({'قبل (76 مستورد منفصلين)': conc(V, 'entity_raw'), 'بعد (دمج النمط الرباعي)': conc(V, 'entity_merged')})
cmp_.index.name = 'المؤشر'
save(cmp_.reset_index(), 'comparison_before_after.csv')
log('\n=== مقارنة قبل/بعد توحيد المستوردين ===')
log(cmp_.round(3).to_string())
top = V.groupby('entity_merged').agg(name=('party_name', 'first'), type=('party_type', 'first'), total=('total', 'sum')).sort_values('total', ascending=False).head(5)
log('\nأعلى 5 (بعد الدمج):'); log(top.round(0).to_string())

# ================================ حفظ الفواتير ================================
cols = ['invoice_id', 'number', 'invoice_date', 'entry_date', 'lag_days', 'party_type', 'party_id', 'entity_raw', 'entity_merged', 'party_name', 'branch',
        'branch_known', 'entered_by', 'sales_id', 'subtotal', 'discount', 'shipping', 'total', 'paid', 'status', 'is_amount_only', 'edited',
        'late_entry', 'backfill', 'probable_dup', 'valid', 'in_trend']
save(inv[cols], 'invoices_clean.csv')
log('\nتم الحفظ في:', os.path.abspath(OUT))
open(os.path.join(OUT, 'quality_report.txt'), 'w', encoding='utf-8').write('\n'.join(LOG))
