"""
01_json_to_sql.py
Reads the Abo Setta JSON backup and writes 01_SQL_Extraction.sql
(DDL + INSERT statements + indexes + views).

Usage:  python 01_json_to_sql.py  backup.json  01_SQL_Extraction.sql

I used plain python (no libraries) so it is easy to explain to the client.
"""
import json
import sys

DDL_PART = r"""-- =====================================================================
-- Abo Setta (أبو ستة) - SQL Extraction File
-- Target DB : PostgreSQL (tested on 16)
-- Source    : AboSetta_FULL_Backup_Realistic_Fictional_Names_2026-12-10.json
-- Author    : (student) - Month 1 project for HVIA x Abo Setta
--
-- How to run:
--   1) createdb abosetta
--   2) psql -d abosetta -f 01_SQL_Extraction.sql
-- (the file is safe to re-run: it drops the old tables first)
--
-- Notes before you read:
--  * I kept the original IDs from the JSON (like CUS-17936...) as primary keys
--    so every row can be traced back to the backup file.
--  * Everything is loaded "as is" (raw) - cancelled invoices are NOT deleted,
--    they just have status = 'cancelled'. Cleaning is done in the views at the
--    bottom of the file, not by throwing data away.
--  * Passwords / hashes from the "users" store are NOT loaded on purpose.
-- =====================================================================

SET client_encoding = 'UTF8';

-- ---------------------------------------------------------------------
-- 0) Drop old objects (so I can re-run the file many times while testing)
-- ---------------------------------------------------------------------
DROP VIEW  IF EXISTS v_party_summary, v_product_stock, v_supplier_summary,
                     v_monthly_sales, v_branch_sales, v_invoices_clean CASCADE;
DROP TABLE IF EXISTS return_items, returns, treasury_additions, ledger_entries,
                     expenses, inventory_movements, inventory_balances,
                     purchase_payments, purchase_items, supplier_purchases,
                     invoice_payments, invoice_items, invoices, products,
                     sales_reps, customers, suppliers, branches CASCADE;

-- ---------------------------------------------------------------------
-- 1) Reference / master tables
-- ---------------------------------------------------------------------

-- 3 branches: 2 wholesale + 1 retail
CREATE TABLE branches (
    branch_id    TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    branch_type  TEXT,                       -- 'wholesale' / 'retail' (I derived it from the name)
    address      TEXT,
    phones       TEXT,                       -- JSON had a list, I joined it with ' | '
    is_active    BOOLEAN DEFAULT TRUE,
    created_at   TIMESTAMPTZ
);

-- In the JSON the "importers" (wholesale traders who BUY from the shop) and the
-- real suppliers (who SELL to the shop) are in the same store called "suppliers".
-- I kept them in one table and added party_type to tell them apart.
CREATE TABLE suppliers (
    supplier_id  TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    phone        TEXT,
    party_type   TEXT NOT NULL CHECK (party_type IN ('supplier', 'importer')),
    notes        TEXT,
    is_active    BOOLEAN DEFAULT TRUE,
    created_at   TIMESTAMPTZ
);

CREATE TABLE customers (
    customer_id  TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    phone        TEXT,
    email        TEXT,
    segment      TEXT,                       -- always 'عادي' in the backup (not useful)
    address      TEXT,
    notes        TEXT,
    branch_id    TEXT REFERENCES branches(branch_id),   -- NULL when empty in JSON
    created_at   TIMESTAMPTZ
);

CREATE TABLE sales_reps (
    rep_id       TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    phone        TEXT,
    branch_id    TEXT REFERENCES branches(branch_id),
    monthly_target NUMERIC(12,2),
    created_at   TIMESTAMPTZ
);

CREATE TABLE products (
    product_id   TEXT PRIMARY KEY,
    sku          TEXT UNIQUE,
    name         TEXT NOT NULL,
    sale_price   NUMERIC(12,2),              -- WARNING: 0 for every product in the backup
    cost_price   NUMERIC(12,2),
    track_stock  BOOLEAN,
    low_stock_level NUMERIC(12,2),           -- 0 for every product (never configured)
    is_active    BOOLEAN,
    needs_setup  BOOLEAN,
    created_at   TIMESTAMPTZ
);

-- ---------------------------------------------------------------------
-- 2) Sales: invoices -> invoice_items / invoice_payments
-- ---------------------------------------------------------------------
CREATE TABLE invoices (
    invoice_id     TEXT PRIMARY KEY,
    invoice_number TEXT NOT NULL UNIQUE,
    invoice_date   DATE NOT NULL,            -- business date typed by the user
    created_at     TIMESTAMPTZ NOT NULL,     -- when it was typed in the system (can be later!)
    party_type     TEXT NOT NULL CHECK (party_type IN ('customer', 'importer', 'supplier')),
    customer_id    TEXT REFERENCES customers(customer_id),
    supplier_id    TEXT REFERENCES suppliers(supplier_id),
    party_name     TEXT,                     -- name copied on the invoice at that time
    branch_id      TEXT REFERENCES branches(branch_id),   -- NULL for ~46% of invoices
    sales_rep_name TEXT,
    subtotal       NUMERIC(14,2) NOT NULL,
    discount       NUMERIC(14,2) NOT NULL DEFAULT 0,
    discount_reason TEXT,
    shipping_cost  NUMERIC(14,2) NOT NULL DEFAULT 0,
    total          NUMERIC(14,2) NOT NULL,
    status         TEXT NOT NULL,            -- 'new' or 'cancelled'
    is_amount_only BOOLEAN NOT NULL DEFAULT FALSE,  -- total typed directly, no item lines
    due_date       DATE,
    notes          TEXT,
    created_by     TEXT,
    -- an invoice belongs either to a customer OR to a supplier-table party, never both
    CONSTRAINT chk_invoice_party CHECK (
        (party_type = 'customer' AND customer_id IS NOT NULL AND supplier_id IS NULL)
     OR (party_type IN ('importer', 'supplier') AND supplier_id IS NOT NULL AND customer_id IS NULL)
    )
);

-- nested "items" array of every invoice becomes one row per line here
CREATE TABLE invoice_items (
    item_id      SERIAL PRIMARY KEY,
    invoice_id   TEXT NOT NULL REFERENCES invoices(invoice_id) ON DELETE CASCADE,
    line_no      INTEGER NOT NULL,           -- position inside the original array
    product_id   TEXT REFERENCES products(product_id),     -- empty for ALL lines (manual lines)
    item_name    TEXT NOT NULL,              -- free text typed by the cashier
    qty          NUMERIC(12,3) NOT NULL,
    unit_price   NUMERIC(12,2) NOT NULL,
    original_price NUMERIC(12,2),
    cost_price   NUMERIC(12,2),              -- 0 for all lines (cost was never recorded on invoices)
    line_total   NUMERIC(14,2) NOT NULL,
    is_manual    BOOLEAN,
    UNIQUE (invoice_id, line_no)
);

-- nested "payments" array of every invoice
CREATE TABLE invoice_payments (
    payment_id     TEXT PRIMARY KEY,
    invoice_id     TEXT NOT NULL REFERENCES invoices(invoice_id) ON DELETE CASCADE,
    receipt_number TEXT,
    amount         NUMERIC(14,2) NOT NULL,
    method         TEXT,                     -- كاش / InstaPay / محفظة
    paid_at        TIMESTAMPTZ,
    notes          TEXT,
    recorded_by    TEXT
);

-- ---------------------------------------------------------------------
-- 3) Purchases from suppliers -> purchase_items / purchase_payments
-- ---------------------------------------------------------------------
CREATE TABLE supplier_purchases (
    purchase_id     TEXT PRIMARY KEY,
    purchase_number TEXT NOT NULL UNIQUE,
    supplier_id     TEXT NOT NULL REFERENCES suppliers(supplier_id),
    purchase_date   DATE NOT NULL,
    created_at      TIMESTAMPTZ,
    branch_id       TEXT REFERENCES branches(branch_id),
    total           NUMERIC(14,2) NOT NULL,
    status          TEXT NOT NULL DEFAULT 'new',   -- 'cancelled' for 2 purchases
    due_date        DATE,
    notes           TEXT,
    created_by      TEXT
);

CREATE TABLE purchase_items (
    item_id      SERIAL PRIMARY KEY,
    purchase_id  TEXT NOT NULL REFERENCES supplier_purchases(purchase_id) ON DELETE CASCADE,
    line_no      INTEGER NOT NULL,
    product_id   TEXT NOT NULL REFERENCES products(product_id),
    item_name    TEXT,
    qty          NUMERIC(12,3) NOT NULL,
    unit_cost    NUMERIC(12,2) NOT NULL,
    line_total   NUMERIC(14,2) NOT NULL,
    UNIQUE (purchase_id, line_no)
);

CREATE TABLE purchase_payments (
    payment_id     TEXT PRIMARY KEY,
    purchase_id    TEXT NOT NULL REFERENCES supplier_purchases(purchase_id) ON DELETE CASCADE,
    receipt_number TEXT,
    amount         NUMERIC(14,2) NOT NULL,
    method         TEXT,
    paid_on        DATE,                     -- source had 2 formats (date and full timestamp)
    notes          TEXT
);

-- ---------------------------------------------------------------------
-- 4) Inventory
-- ---------------------------------------------------------------------
CREATE TABLE inventory_balances (
    product_id   TEXT NOT NULL REFERENCES products(product_id),
    location_id  TEXT NOT NULL,              -- only 'MAIN' exists in the backup
    qty          NUMERIC(12,3) NOT NULL,
    updated_at   TIMESTAMPTZ,
    PRIMARY KEY (product_id, location_id)
);

CREATE TABLE inventory_movements (
    movement_id   TEXT PRIMARY KEY,
    product_id    TEXT NOT NULL REFERENCES products(product_id),
    location_id   TEXT,
    delta         NUMERIC(12,3) NOT NULL,
    after_qty     NUMERIC(12,3),
    movement_type TEXT,                      -- supplier_purchase / edit_purchase / delete_party_reversal
    reference     TEXT,
    created_at    TIMESTAMPTZ
);

-- ---------------------------------------------------------------------
-- 5) Money: expenses, ledger (account balances), returns, treasury
-- ---------------------------------------------------------------------
CREATE TABLE expenses (
    expense_id     TEXT PRIMARY KEY,
    amount         NUMERIC(14,2) NOT NULL,
    payment_method TEXT,
    reason         TEXT,
    notes          TEXT,
    created_by     TEXT,
    created_at     TIMESTAMPTZ
);

-- sign convention in the JSON (checked by looking at the data):
--   importer rows : + means the importer owes us,   - means he paid us
--   supplier rows : - means we owe the supplier,    + means we paid him
CREATE TABLE ledger_entries (
    ledger_id      TEXT PRIMARY KEY,
    supplier_id    TEXT NOT NULL REFERENCES suppliers(supplier_id),
    party_type     TEXT,
    amount         NUMERIC(14,2) NOT NULL,
    kind           TEXT,                     -- manual_balance / settlement / return_balance
    source         TEXT,
    entry_date     DATE,
    method         TEXT,
    receipt_number TEXT,
    notes          TEXT,
    created_at     TIMESTAMPTZ
);

CREATE TABLE returns (
    return_id      TEXT PRIMARY KEY,
    invoice_id     TEXT REFERENCES invoices(invoice_id),
    party_type     TEXT,
    return_type    TEXT,
    returned_value NUMERIC(14,2),
    replacement_value NUMERIC(14,2),
    difference     NUMERIC(14,2),
    reason         TEXT,
    return_date    DATE,
    created_by     TEXT
);

CREATE TABLE return_items (
    item_id     SERIAL PRIMARY KEY,
    return_id   TEXT NOT NULL REFERENCES returns(return_id) ON DELETE CASCADE,
    item_name   TEXT,
    qty         NUMERIC(12,3),
    unit_price  NUMERIC(12,2),
    restock     BOOLEAN
);

CREATE TABLE treasury_additions (
    addition_id    TEXT PRIMARY KEY,
    amount         NUMERIC(14,2) NOT NULL,
    payment_method TEXT,
    reason         TEXT,
    branch_id      TEXT REFERENCES branches(branch_id),
    created_by     TEXT,
    created_at     TIMESTAMPTZ
);

"""

TAIL_PART = r"""
-- ---------------------------------------------------------------------
-- 7) Indexes (basic ones for the queries I need in the analysis)
-- ---------------------------------------------------------------------
CREATE INDEX idx_invoices_date        ON invoices (invoice_date);
CREATE INDEX idx_invoices_customer    ON invoices (customer_id);
CREATE INDEX idx_invoices_supplier    ON invoices (supplier_id);
CREATE INDEX idx_invoices_branch      ON invoices (branch_id);
CREATE INDEX idx_invoices_status      ON invoices (status);
CREATE INDEX idx_items_invoice        ON invoice_items (invoice_id);
CREATE INDEX idx_items_name           ON invoice_items (item_name);
CREATE INDEX idx_inv_pay_invoice      ON invoice_payments (invoice_id);
CREATE INDEX idx_purchases_supplier   ON supplier_purchases (supplier_id);
CREATE INDEX idx_purchases_date       ON supplier_purchases (purchase_date);
CREATE INDEX idx_pur_items_purchase   ON purchase_items (purchase_id);
CREATE INDEX idx_pur_items_product    ON purchase_items (product_id);
CREATE INDEX idx_movements_product    ON inventory_movements (product_id);
CREATE INDEX idx_ledger_supplier      ON ledger_entries (supplier_id);
CREATE INDEX idx_expenses_created     ON expenses (created_at);

-- ---------------------------------------------------------------------
-- 8) Cleaned views (this is the "light cleaning" layer for analysis)
--    Rules I used:
--      - cancelled invoices are removed
--      - empty branch becomes 'غير محدد' (unknown) instead of NULL
--      - paid amount = sum of invoice_payments
-- ---------------------------------------------------------------------
CREATE VIEW v_invoices_clean AS
SELECT  i.invoice_id,
        i.invoice_number,
        i.invoice_date,
        i.party_type,
        COALESCE(i.customer_id, i.supplier_id)       AS party_id,
        i.party_name,
        COALESCE(b.name, 'غير محدد')                  AS branch_name,
        i.total,
        i.discount,
        i.is_amount_only,
        COALESCE(p.paid_amount, 0)                    AS paid_amount,
        i.total - COALESCE(p.paid_amount, 0)          AS balance_due,
        COALESCE(it.items_count, 0)                   AS items_count
FROM invoices i
LEFT JOIN branches b ON b.branch_id = i.branch_id
LEFT JOIN (SELECT invoice_id, SUM(amount) AS paid_amount
           FROM invoice_payments GROUP BY invoice_id) p ON p.invoice_id = i.invoice_id
LEFT JOIN (SELECT invoice_id, COUNT(*) AS items_count
           FROM invoice_items GROUP BY invoice_id) it ON it.invoice_id = i.invoice_id
WHERE i.status <> 'cancelled';

CREATE VIEW v_monthly_sales AS
SELECT  date_trunc('month', invoice_date)::date AS month,
        COUNT(*)                                AS invoices,
        SUM(total)                              AS revenue,
        ROUND(AVG(total), 2)                    AS avg_invoice
FROM v_invoices_clean
GROUP BY 1
ORDER BY 1;

CREATE VIEW v_branch_sales AS
SELECT  branch_name,
        COUNT(*)            AS invoices,
        SUM(total)          AS revenue,
        ROUND(AVG(total),2) AS avg_invoice,
        SUM(balance_due)    AS unpaid
FROM v_invoices_clean
GROUP BY branch_name
ORDER BY revenue DESC;

-- one row per buyer (customer / importer / supplier) -> base table for RFM
CREATE VIEW v_party_summary AS
SELECT  party_type,
        party_id,
        party_name,
        COUNT(*)                                          AS frequency,
        SUM(total)                                        AS monetary,
        MIN(invoice_date)                                 AS first_purchase,
        MAX(invoice_date)                                 AS last_purchase,
        (SELECT MAX(invoice_date) FROM v_invoices_clean) - MAX(invoice_date) AS recency_days,
        SUM(balance_due)                                  AS unpaid
FROM v_invoices_clean
GROUP BY party_type, party_id, party_name;

CREATE VIEW v_product_stock AS
SELECT  p.product_id,
        p.name,
        p.cost_price,
        COALESCE(SUM(b.qty), 0)                       AS qty_on_hand,
        COALESCE(SUM(b.qty), 0) * p.cost_price        AS stock_value_at_cost
FROM products p
LEFT JOIN inventory_balances b ON b.product_id = p.product_id
GROUP BY p.product_id, p.name, p.cost_price;

-- supplier balance: negative = we still owe the supplier
CREATE VIEW v_supplier_summary AS
SELECT  s.supplier_id,
        s.name,
        COALESCE(pu.purchases_count, 0)  AS purchases_count,
        COALESCE(pu.purchases_total, 0)  AS purchases_total,
        COALESCE(pp.paid_on_purchases,0) AS paid_on_purchases,
        COALESCE(l.ledger_sum, 0)        AS ledger_sum,
        COALESCE(l.ledger_sum, 0) - COALESCE(pu.purchases_total, 0)
            + COALESCE(pp.paid_on_purchases, 0) AS net_balance
FROM suppliers s
LEFT JOIN (SELECT supplier_id, COUNT(*) AS purchases_count, SUM(total) AS purchases_total
           FROM supplier_purchases WHERE status <> 'cancelled' GROUP BY supplier_id) pu
       ON pu.supplier_id = s.supplier_id
LEFT JOIN (SELECT sp.supplier_id, SUM(pp.amount) AS paid_on_purchases
           FROM purchase_payments pp JOIN supplier_purchases sp USING (purchase_id)
           WHERE sp.status <> 'cancelled' GROUP BY sp.supplier_id) pp
       ON pp.supplier_id = s.supplier_id
LEFT JOIN (SELECT supplier_id, SUM(amount) AS ledger_sum
           FROM ledger_entries GROUP BY supplier_id) l
       ON l.supplier_id = s.supplier_id
WHERE s.party_type = 'supplier';

-- ---------------------------------------------------------------------
-- 9) Quick sanity checks (run these after loading and compare with the JSON)
--    Expected: invoices 404 | invoice_items 2010 | customers 44 | products 181
--              suppliers 106 | supplier_purchases 72 | purchase_items 242
-- ---------------------------------------------------------------------
SELECT 'branches' AS table_name, COUNT(*) AS rows FROM branches
UNION ALL SELECT 'customers',          COUNT(*) FROM customers
UNION ALL SELECT 'suppliers',          COUNT(*) FROM suppliers
UNION ALL SELECT 'products',           COUNT(*) FROM products
UNION ALL SELECT 'invoices',           COUNT(*) FROM invoices
UNION ALL SELECT 'invoice_items',      COUNT(*) FROM invoice_items
UNION ALL SELECT 'invoice_payments',   COUNT(*) FROM invoice_payments
UNION ALL SELECT 'supplier_purchases', COUNT(*) FROM supplier_purchases
UNION ALL SELECT 'purchase_items',     COUNT(*) FROM purchase_items
UNION ALL SELECT 'purchase_payments',  COUNT(*) FROM purchase_payments
UNION ALL SELECT 'inventory_balances', COUNT(*) FROM inventory_balances
UNION ALL SELECT 'inventory_movements',COUNT(*) FROM inventory_movements
UNION ALL SELECT 'expenses',           COUNT(*) FROM expenses
UNION ALL SELECT 'ledger_entries',     COUNT(*) FROM ledger_entries;

-- total revenue of all invoices (should be about 1,523,964.43 incl. cancelled)
SELECT SUM(total) AS revenue_all, SUM(total) FILTER (WHERE status <> 'cancelled') AS revenue_clean
FROM invoices;

-- example analysis query: top 10 buyers
-- SELECT party_name, frequency, monetary FROM v_party_summary ORDER BY monetary DESC LIMIT 10;
"""

json_path = sys.argv[1] if len(sys.argv) > 1 else "AboSetta_FULL_Backup.json"
out_path = sys.argv[2] if len(sys.argv) > 2 else "01_SQL_Extraction.sql"

with open(json_path, encoding="utf-8") as f:
    db = json.load(f)
stores = db["stores"]          # every table of the app lives inside "stores"


# ---------- small helper functions ----------
def q(v):
    """Turn a python value into a SQL literal (very simple version)."""
    if v is None or v == "":
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def ts(v):
    """ISO string -> timestamp literal (NULL if empty)."""
    return q(v) if v else "NULL"


def dt(v):
    """Keep only YYYY-MM-DD. Some fields are 'YYYY-MM-DD', others full ISO timestamps."""
    return q(str(v)[:10]) if v else "NULL"


def branch_ref(v):
    return q(v) if v else "NULL"          # empty string in JSON -> NULL


lines = []                              # all the INSERT text goes here


def insert(table, columns, rows, batch=100):
    """Write multi-row INSERTs (100 rows each) so the file stays readable."""
    if not rows:
        return
    lines.append(f"-- {table}: {len(rows)} rows")
    for start in range(0, len(rows), batch):
        chunk = rows[start:start + batch]
        lines.append(f"INSERT INTO {table} ({', '.join(columns)}) VALUES")
        lines.append(",\n".join("  (" + ", ".join(r) + ")" for r in chunk) + ";")
    lines.append("")


# ---------- 1) branches ----------
rows = []
for b in stores["branches"]:
    # my own small rule: name has "جملة" -> wholesale, "قطاعي" -> retail
    btype = "wholesale" if "جملة" in b["name"] else "retail" if "قطاعي" in b["name"] else None
    rows.append([q(b["id"]), q(b["name"]), q(btype), q(b.get("address")),
                 q(" | ".join(b.get("phones", []))), q(b.get("active", True)), ts(b.get("createdAt"))])
insert("branches", ["branch_id", "name", "branch_type", "address", "phones", "is_active", "created_at"], rows)

# ---------- 2) suppliers (suppliers + importers) ----------
rows = [[q(s["id"]), q(s["name"]), q(s.get("phone")), q(s["type"]), q(s.get("notes")),
         q(s.get("active", True)), ts(s.get("createdAt"))] for s in stores["suppliers"]]
insert("suppliers", ["supplier_id", "name", "phone", "party_type", "notes", "is_active", "created_at"], rows)

# ---------- 3) customers ----------
rows = [[q(c["id"]), q(c["name"]), q(c.get("phone")), q(c.get("email")), q(c.get("segment")),
         q(c.get("address")), q(c.get("notes")), branch_ref(c.get("branchId")), ts(c.get("createdAt"))]
        for c in stores["customers"]]
insert("customers", ["customer_id", "name", "phone", "email", "segment", "address", "notes",
                     "branch_id", "created_at"], rows)

# ---------- 4) sales reps ----------
rows = [[q(s["id"]), q(s["name"]), q(s.get("phone")), branch_ref(s.get("branchId")),
         q(s.get("target", 0)), ts(s.get("createdAt"))] for s in stores["sales"]]
insert("sales_reps", ["rep_id", "name", "phone", "branch_id", "monthly_target", "created_at"], rows)

# ---------- 5) products ----------
rows = [[q(p["id"]), q(p.get("sku")), q(p["name"]), q(p.get("salePrice", 0)), q(p.get("costPrice", 0)),
         q(p.get("trackStock")), q(p.get("lowStock", 0)), q(p.get("active")), q(p.get("needsSetup")),
         ts(p.get("createdAt"))] for p in stores["products"]]
insert("products", ["product_id", "sku", "name", "sale_price", "cost_price", "track_stock",
                    "low_stock_level", "is_active", "needs_setup", "created_at"], rows)

# ---------- 6) invoices + nested items + nested payments ----------
inv_rows, item_rows, pay_rows = [], [], []
for i in stores["invoices"]:
    ptype = i["accountPartyType"]                    # customer / importer / supplier
    cust_id = i["customerId"] if ptype == "customer" else None
    sup_id = i["customerId"] if ptype != "customer" else None   # importer & supplier ids live in suppliers table
    inv_rows.append([
        q(i["id"]), q(i["number"]), dt(i["date"]), ts(i["createdAt"]), q(ptype), q(cust_id), q(sup_id),
        q(i.get("customerName")), branch_ref(i.get("branchId")), q(i.get("salesName")),
        q(i["subtotal"]), q(i.get("discount", 0)), q(i.get("discountReason")), q(i.get("shippingCost", 0)),
        q(i["total"]), q(i["status"]), q(bool(i.get("amountOnly"))), dt(i.get("dueDate")),
        q(i.get("notes")), q(i.get("createdBy"))])
    # nested items -> one row per line
    for n, it in enumerate(i["items"], start=1):
        item_rows.append([q(i["id"]), str(n), q(it.get("productId") or None), q(it["name"]), q(it["qty"]),
                          q(it["unitPrice"]), q(it.get("originalPrice")), q(it.get("costPrice", 0)),
                          q(it["lineTotal"]), q(it.get("manual"))])
    # nested payments -> one row per payment
    for p in i["payments"]:
        pay_rows.append([q(p["id"]), q(i["id"]), q(p.get("receiptNumber")), q(p["amount"]), q(p.get("method")),
                         ts(p.get("date")), q(p.get("notes")), q(p.get("recordedBy"))])

insert("invoices", ["invoice_id", "invoice_number", "invoice_date", "created_at", "party_type", "customer_id",
                    "supplier_id", "party_name", "branch_id", "sales_rep_name", "subtotal", "discount",
                    "discount_reason", "shipping_cost", "total", "status", "is_amount_only", "due_date",
                    "notes", "created_by"], inv_rows, batch=50)
insert("invoice_items", ["invoice_id", "line_no", "product_id", "item_name", "qty", "unit_price",
                         "original_price", "cost_price", "line_total", "is_manual"], item_rows)
insert("invoice_payments", ["payment_id", "invoice_id", "receipt_number", "amount", "method", "paid_at",
                            "notes", "recorded_by"], pay_rows)

# ---------- 7) supplier purchases + nested items + nested payments ----------
pur_rows, pit_rows, ppay_rows = [], [], []
for p in stores["supplierPurchases"]:
    pur_rows.append([q(p["id"]), q(p["number"]), q(p["supplierId"]), dt(p["date"]), ts(p.get("createdAt")),
                     branch_ref(p.get("branchId")), q(p["total"]), q(p.get("status", "new")),
                     dt(p.get("dueDate")), q(p.get("notes")), q(p.get("creator"))])
    for n, it in enumerate(p["items"], start=1):
        pit_rows.append([q(p["id"]), str(n), q(it["productId"]), q(it.get("name")), q(it["qty"]),
                         q(it["unitCost"]), q(it["lineTotal"])])
    for pay in p.get("payments", []):
        ppay_rows.append([q(pay["id"]), q(p["id"]), q(pay.get("receiptNumber")), q(pay["amount"]),
                          q(pay.get("method")), dt(pay.get("date")), q(pay.get("notes"))])
insert("supplier_purchases", ["purchase_id", "purchase_number", "supplier_id", "purchase_date", "created_at",
                              "branch_id", "total", "status", "due_date", "notes", "created_by"], pur_rows)
insert("purchase_items", ["purchase_id", "line_no", "product_id", "item_name", "qty", "unit_cost",
                          "line_total"], pit_rows)
insert("purchase_payments", ["payment_id", "purchase_id", "receipt_number", "amount", "method", "paid_on",
                             "notes"], ppay_rows)

# ---------- 8) inventory ----------
rows = [[q(b["productId"]), q(b["locationId"]), q(b["qty"]), ts(b.get("updatedAt"))]
        for b in stores["inventoryBalances"]]
insert("inventory_balances", ["product_id", "location_id", "qty", "updated_at"], rows)

rows = [[q(m["id"]), q(m["productId"]), q(m.get("locationId")), q(m["delta"]), q(m.get("afterQty")),
         q(m.get("type")), q(m.get("reference")), ts(m.get("createdAt"))] for m in stores["inventoryMovements"]]
insert("inventory_movements", ["movement_id", "product_id", "location_id", "delta", "after_qty",
                               "movement_type", "reference", "created_at"], rows)

# ---------- 9) expenses, ledger, returns, treasury ----------
rows = [[q(e["id"]), q(e["amount"]), q(e.get("paymentMethod")), q(e.get("reason")), q(e.get("notes")),
         q(e.get("admin")), ts(e.get("createdAt"))] for e in stores["expenses"]]
insert("expenses", ["expense_id", "amount", "payment_method", "reason", "notes", "created_by", "created_at"], rows)

rows = [[q(l["id"]), q(l["partyId"]), q(l.get("partyType")), q(l["amount"]), q(l.get("kind")),
         q(l.get("source")), dt(l.get("date")), q(l.get("method")), q(l.get("receiptNumber")),
         q(l.get("notes")), ts(l.get("createdAt"))] for l in stores["ledger"]]
insert("ledger_entries", ["ledger_id", "supplier_id", "party_type", "amount", "kind", "source", "entry_date",
                          "method", "receipt_number", "notes", "created_at"], rows)

ret_rows, ritem_rows = [], []
for r in stores["returns"]:
    ret_rows.append([q(r["id"]), q(r.get("invoiceId")), q(r.get("partyType")), q(r.get("type")),
                     q(r.get("returnedValue")), q(r.get("replacementValue")), q(r.get("difference")),
                     q(r.get("reason")), dt(r.get("date")), q(r.get("by"))])
    for it in r.get("returnedItems", []):
        ritem_rows.append([q(r["id"]), q(it.get("name")), q(it.get("qty")), q(it.get("unitPrice")),
                           q(it.get("restock"))])
insert("returns", ["return_id", "invoice_id", "party_type", "return_type", "returned_value",
                   "replacement_value", "difference", "reason", "return_date", "created_by"], ret_rows)
insert("return_items", ["return_id", "item_name", "qty", "unit_price", "restock"], ritem_rows)

rows = [[q(t["id"]), q(t["amount"]), q(t.get("paymentMethod")), q(t.get("reason")),
         branch_ref(t.get("branchId")), q(t.get("createdBy")), ts(t.get("createdAt"))]
        for t in stores["treasuryAdditions"]]
insert("treasury_additions", ["addition_id", "amount", "payment_method", "reason", "branch_id",
                              "created_by", "created_at"], rows)

# ---------- write the final file: DDL + data + indexes/views ----------
with open(out_path, "w", encoding="utf-8") as f:
    f.write(DDL_PART)
    f.write("-- ---------------------------------------------------------------------\n")
    f.write("-- 6) DATA (generated by 01_json_to_sql.py from the JSON backup)\n")
    f.write("-- ---------------------------------------------------------------------\n")
    f.write("BEGIN;\n\n")
    f.write("\n".join(lines))
    f.write("\nCOMMIT;\n")
    f.write(TAIL_PART)

print("done ->", out_path, "|", len(lines), "lines of inserts")
