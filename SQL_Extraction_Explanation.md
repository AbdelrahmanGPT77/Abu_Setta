# 01 – SQL Extraction Explanation (Abo Setta / أبو ستة)

**Files for this deliverable**
- `01_SQL_Extraction.sql` – the main file (tables + data + indexes + views). Run it in PostgreSQL.
- `01_json_to_sql.py` – the small Python script I used to generate the INSERT statements from the JSON backup (optional, only if you need to regenerate the file).

How to run it:

```
createdb abosetta
psql -d abosetta -f 01_SQL_Extraction.sql
```

I tested it on PostgreSQL 16: it loads with no errors, it can be re-run (it drops the old tables first), and the row counts match the JSON.

---

## 0. The main tables I worked with (and my assumptions)

The JSON has a top-level key `stores` with 25 "stores" (think: tables). These are the ones I used:

| JSON store | Rows | SQL table(s) |
|---|---|---|
| branches | 3 | `branches` |
| customers | 44 | `customers` |
| suppliers | 106 | `suppliers` (30 real suppliers + 76 "importers") |
| products | 181 | `products` |
| invoices | 404 | `invoices`, `invoice_items` (2,010), `invoice_payments` (265) |
| supplierPurchases | 72 | `supplier_purchases`, `purchase_items` (242), `purchase_payments` (15) |
| inventoryBalances / inventoryMovements | 181 / 256 | `inventory_balances`, `inventory_movements` |
| expenses | 57 | `expenses` |
| ledger | 302 | `ledger_entries` |
| sales, returns, treasuryAdditions | 6 / 1 / 1 | `sales_reps`, `returns` + `return_items`, `treasury_additions` |

**Assumptions I had to make (please confirm with the client):**
1. **"Importers" are wholesale buyers, not sellers.** In the JSON they sit inside the `suppliers` store (`type = "importer"`), but 229 of the 404 invoices are sold *to* them, and their ledger balances are positive (they owe the shop). Real suppliers (`type = "supplier"`) are the ones in `supplierPurchases`.
2. `invoice.date` is the business date. `invoice.createdAt` is the time somebody typed it in. I kept both.
3. Ledger sign: for importers `+` means they owe us; for suppliers `-` means we owe them. I checked this by looking at the opening balances and settlements.
4. I did **not** load `users` (it has password hashes), and I skipped `notifications` (404), `audit` (1,222) and `approvals` (1,853) because they are system logs, not business data. Several stores are empty (categories, stockTransfers, partners, etc.).

---

## 1. How I decided the table structure

- **One JSON store → one table**, then I split anything that is a list inside a record into a child table (see section 2).
- I **kept the original IDs** (like `CUS-1793648978153-3cigh`) as primary keys. It is not the prettiest, but every row can be traced back to the backup, and the foreign keys already exist in the data.
- **Foreign keys everywhere it made sense**: invoices → customers / suppliers / branches, items → invoices, purchases → suppliers, balances → products, etc.
- **Invoices have two possible "buyer" tables** (customers, or the suppliers table for importers). I added `party_type` plus two nullable FKs (`customer_id`, `supplier_id`) and a `CHECK` constraint so that exactly one is filled and it matches the type.
- **Dates**: business dates are `DATE`, system timestamps are `TIMESTAMPTZ`.
- **Money** is `NUMERIC(14,2)` (never float).
- **Raw first, clean later**: I did not delete cancelled invoices or fix values while loading. Cleaning is in the views at the bottom (`v_invoices_clean`, `v_branch_sales`, `v_monthly_sales`, `v_party_summary`, `v_product_stock`, `v_supplier_summary`). I think this is safer, because the client can always see what was in the original data.
- **Indexes**: only simple ones on dates, foreign keys and the status column. With ~4,100 rows total, performance is not a problem, I just wanted the normal good habits.

## 2. How I handled nested items (invoice items, purchase items)

In the JSON, every invoice has an `items` list and a `payments` list inside it. A list inside a column is bad for SQL analysis, so:

- `invoices.items[]` → table `invoice_items` (one row per line, with `line_no` to keep the original order).
- `invoices.payments[]` → table `invoice_payments`.
- `supplierPurchases.items[]` → `purchase_items`, and `payments[]` → `purchase_payments`.
- `returns.returnedItems[]` → `return_items`.

The Python script loops over each invoice and writes one INSERT row per item/payment. After loading I checked that for every invoice with items, `SUM(line_total) = subtotal` (0 mismatches), and that `total = subtotal - discount + shipping` for all 404.

## 3. Data quality issues I noticed while extracting

Most important first:

1. **Every invoice line is a manual line.** All 2,010 lines have an empty `productId` and `cost_price = 0`. So sales are not linked to the product list at all, and we cannot calculate profit per invoice.
2. **All 181 products have `sale_price = 0`** and `needsSetup = true`; `low_stock_level` is 0 for all of them.
3. **Stock only goes up.** The 256 inventory movements are all purchases (247), purchase edits (4) or reversals (5). Sales never reduce stock, so stock quantities are overstated.
4. **Branch is empty on 185 of 404 invoices (46%)**. After removing cancelled invoices it is 179 invoices = 57% of revenue. I stored these as `NULL`.
5. **Dates**: 83 invoices were typed in on a different day than their invoice date (some up to 34 days later, one is even dated 16 days *after* it was entered), and 17 invoices are dated before the system started (29 Oct). Payment dates in purchases come in two formats (`2026-11-23` and a full timestamp), so I cast them to `DATE`.
6. **24 "amount-only" invoices** have a total but no item lines (102,570 EGP).
7. **11 cancelled invoices** (60,964 EGP) and 2 cancelled purchases (11,775 EGP). Kept, flagged by `status`.
8. **Payments**: 172 invoices have no payment at all, and 1 invoice is paid more than its total.
9. **Ledger labels don't always match**: 10 ledger rows say `importer` but belong to parties that are real suppliers in the suppliers table (about −288K EGP net). Because of this I join the ledger by the party id, not by the label.
10. **Near-duplicate product names** (9 rows): for example `توب 1سم`, `توب 1 سم`, `توب1سم` are three products with costs 45, 90 and 40. Same for `ستان 3.5ملي` / `ستان 3.5 ملي`.
11. **Strange costs**: four products cost more than 10,000 EGP each (`ستان 2سم` 31,875, `ستان 4سم` 32,300, etc.), most probably a different unit (a big roll or a carton) than the others.
12. **Customer `segment` is "عادي" for all 44** (useless column) and some phones are obviously placeholders (`00000`, `012222`).
13. One invoice line is literally named `الاجمالي` (10,000 EGP) – somebody typed the total as an item. There are also a few very short names (`م`, `مم`).
14. Importer names look like the same group with different prefixes (`شركة رواق الشرق...`, `مؤسسة رواق الشرق...`, `مركز رواق الشرق...`). The phone numbers are different so I did **not** merge them, but it is worth asking the client.

## 4. Why PostgreSQL

- It is free, runs on every OS, and is what the project brief calls "PostgreSQL / SQL Workbench style".
- Good Arabic (UTF-8) support. I did not have any encoding problems.
- Real `NUMERIC`, `DATE`, `CHECK` and foreign keys – useful for a messy dataset like this where I want the database to protect me.
- Window functions and `FILTER` make the analysis queries (RFM, running totals) short.
- It connects directly to Python/pandas and to Streamlit later.
- SQLite would also work for ~4,000 rows, but PostgreSQL is what a real client system would grow into.

---

## 5. Should I build a full star-schema Data Warehouse + ETL?

### ✅ Answer: **Yes, do a simplified version.** No, don't build the full thing.

**Why not the full version**
- The data is tiny: about 4,100 rows in total, 404 invoices, 44 customers, ~2 months of history. A warehouse with scheduled ETL (Airflow, SSIS, etc.) is made for millions of rows and many source systems. Here it would take longer to set up than to analyse the data.
- There is **one source only** (one JSON backup). The hard parts of ETL (merging systems, incremental loads, change tracking) do not exist here.
- I am a beginner in DW/ETL. Spending the month on tools would leave less time for what the client really needs: clean numbers and a dashboard.
- The data itself still has big holes (no product link, no branch on half the invoices). A fancy warehouse built on top of this would just store the same problems in a prettier shape.

**Why still do a simplified version (not "nothing")**
- The brief shows a star schema (`Fact_Sales` with Date / Product / Customer / Store dimensions), so the client expects to see that idea.
- A simple model makes the dashboard queries easier and gives a clear base for Month 2.

**What the simplified version is (my plan)**
1. Keep the operational tables I already created (they are the "cleaned layer").
2. Add views, not a new database:
   - `fact_sales` = one row per invoice line (invoice date, party, branch, item name, qty, price, line total).
   - `dim_date` (generated with `generate_series`), `dim_party` (customers + importers), `dim_branch`, and `dim_item_family` (first word of the item name, until real product links exist).
3. Treat my Python script as the "ETL": **Extract** the JSON → **Transform** (clean/normalise) → **Load** into PostgreSQL. Run it by hand when a new backup arrives.
4. Revisit a real warehouse only when: invoices are linked to products, there are 12+ months of data, or a second source system appears.

**Most useful thing the client can do right now (it matters more than any warehouse):** pick the product and the branch on every invoice, and enter the sale price in the product list.
