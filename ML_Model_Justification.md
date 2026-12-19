# 03 – Machine Learning Model Selection & Justification (Abo Setta / أبو ستة)

All numbers below were computed on the real backup (see `02_eda.py`). I kept the plan small on purpose: **87 buyers, 393 invoices, about 6 weeks of properly recorded data.**

---

## 1. Which problem should we solve?

I looked at the five usual retail problems and checked whether the data can support each one:

| Candidate problem | Can this data support it? | Verdict |
|---|---|---|
| **Customer segmentation** | 87 buyers with recency, frequency and spend. Enough for a simple, explainable grouping. | ✅ **Chosen** |
| Sales forecasting | Only ~6 usable weeks, and one of them (16 Nov) is a recording gap. I tried 3 simple baselines (see §3.3): the error was about the size of the weekly sales itself. | ❌ Not with ML. Use a simple average for now |
| Churn prediction | Nobody has been absent for more than 28 days (window is 10 weeks), so there are no "lost" customers to learn from. | ❌ Not possible yet |
| Product recommendation | Needs product-level baskets. 100% of invoice lines are free-text, only 10% match a product name exactly. | ❌ Not possible yet |
| Inventory prediction | Stock is never reduced by sales, so the "stock" label is wrong. | ❌ Not possible yet |

**Business problem:** *"Who are my customers, which few of them bring most of the money, and who should I follow up with (for repeat sales or for collecting money)?"* This fits the shop: 20 accounts make 88% of revenue, and 60% of invoiced money is still uncollected.

## 2. Chosen approach

**RFM features + K-Means clustering with k = 3**, on log-transformed and standardised values. The result is also shown in the dashboard.

- **R**ecency = days since last invoice (to 11 Dec), **F**requency = number of invoices, **M**onetary = total invoiced.
- Clusters are named by their medians, so the owner sees names, not numbers.

Result on the full data:

| Segment | Buyers | Median invoices | Median spend | Median recency | Share of revenue | Unpaid |
|---|---|---|---|---|---|---|
| 🥇 Key accounts (19 importers, 1 customer) | 20 | 6 | 17,804 | 6 days | **88%** | 807K |
| 🙂 Active retail customers (all customers) | 36 | 2 | 1,960 | 1 day | 7% | 40K |
| 💤 Occasional buyers (23 importers, 6 customers, 2 suppliers) | 31 | 1 | 1,260 | 10 days | 5% | 34K |

## 3. Why this and not the alternatives?

### 3.1 Clustering algorithms (same features, tested on the real data)

| Option | What I found | Verdict |
|---|---|---|
| **K-Means (log-scaled), k=3** | Silhouette **0.383**, bootstrap stability (ARI over 200 resamples) **0.80**; groups of 20 / 31 / 36 that make business sense | ✅ chosen |
| K-Means k=4 | Silhouette 0.368, stability 0.67; the extra group just splits tiny one-time customers | Possible, less stable |
| Hierarchical (Ward) | Silhouette 0.326 (k=3), 0.330 (k=4); a tiny 6-buyer group appears at k=4 | Fine, but worse score and no benefit with 87 points |
| Gaussian Mixture | Silhouette 0.284 (k=3), 0.188 (k=4) | Needs more data to estimate its parameters |
| DBSCAN | Very sensitive: eps 0.5 → 6 clusters and 40 of 87 buyers labelled "noise"; eps 0.8 → 2 clusters | Not suitable: no stable setting |
| Simple RFM score (rank 1–3 each, sum 3–9) | Works and is easy to explain, but the cut-offs are arbitrary | Keep as a backup / fallback in the dashboard |
| K-Means **without** the log transform | Silhouette looks higher (0.50) **but** the groups are 18 / 67 / 2 (k=3) because the 610K buyer takes a cluster alone | ❌ A good score for a useless result |

**Why K-Means wins:** it is simple to explain to a shop owner ("groups of similar customers"), fast, deterministic with a fixed seed, works with ~90 points, and gave the best silhouette and stability. The log transform is essential because money is extremely skewed (median 2,255 EGP vs max 610,670).

### 3.2 Other approaches I considered and parked
- **Deep learning / neural nets, gradient boosting:** need hundreds or thousands of labelled rows. We have 87 buyers and no labels.
- **ARIMA / Prophet for forecasting:** need many months with seasonality. Not now.
- **Association rules / collaborative filtering:** need product-level baskets (not available yet).

### 3.3 The forecasting check (why I did not use ML for it)
Walk-forward test on weekly revenue (weeks from 2 Nov; the partial last week excluded), one week ahead, only 2 test weeks:

| Method | Mean absolute error (EGP) |
|---|---|
| Last week = next week | 270,996 |
| Average of last 3 weeks | 295,943 |
| Straight-line trend | 272,920 |

The average week is 250,430 EGP, so the error is more than 100% of what we try to predict. With the data this short and this uneven, any complex model would only memorise noise. The dashboard therefore shows a plain **average of the last 4 complete weeks with the min–max range**, clearly labelled as a rough estimate.

## 4. How I prepare the features
1. Keep only non-cancelled invoices; use `invoice.date`.
2. Group by buyer id (customer or importer). Reference date = last invoice date + 1.
3. Build R, F, M (plus `avg_ticket`, `lifetime_days`, `unpaid` for describing the groups, **not** for clustering).
4. `log1p` on R, F and M (they are heavily skewed), then `StandardScaler` so no feature dominates.
5. K-Means with `n_init=20`, `random_state=42`.
6. Rank clusters by median spend and frequency, then give names.
7. Keep the biggest buyer in. Removing it would hide the most important customer; the log transform already stops it from distorting the groups.

## 5. How I evaluate it
- **Silhouette score** for k = 2…6 (0.33, **0.38**, 0.37, 0.37, 0.38). Values near 0.4 mean "reasonable but overlapping", which is honest for this data size.
- **Stability**: re-fit on 200 bootstrap samples and compare with ARI → 0.80 for k=3 (0.67 for k=4).
- **Business sanity check**: do the groups match what the owner knows (big importers vs small retail)? Yes.
- **Size check**: no group below ~20 buyers.
- **Later (Month 2+):** re-run every month and check whether buyers move between groups as expected, and whether "key accounts" really keep buying. A real hold-out test is only possible once there are 6+ months of data.

## 6. Expected business value for Abo Setta
1. **Protect the key accounts:** 20 buyers = 88% of revenue. A short monthly check on them (prices, delivery, payment) is cheap insurance.
2. **Collect money faster:** 807K of the ~882K unpaid is with the key accounts. A segment-based "who owes me" list tells the owner whom to call first.
3. **Grow the retail side:** 36 active customers are loyal but small; bundles or quantity offers can raise their basket (median 1,960 EGP).
4. **Reactivate the occasional buyers:** 31 buyers bought once; a WhatsApp message with new arrivals is a very low cost action.
5. **It builds the habit of looking at customers, not only products** and shows the shop what data it needs to record (product, branch, same-day entry).

## 7. Limits (please read before presenting)
- **87 buyers and ~6 weeks.** The groups are a *first picture*, not a final truth; a few buyers could change group with new data.
- One buyer is 42% of revenue, so the key-account group depends on a handful of customers.
- Wholesale and retail behave differently; once there is more data it may be better to cluster them separately.
- No ML is used for forecasting, churn or recommendation, on purpose, because the data can't support it yet.

## 8. Roadmap
- **Now:** RFM + K-Means (done, in the dashboard).
- **After 3–6 months with product-linked invoices:** product recommendation (basket analysis), then weekly sales forecasting with seasonality (Egyptian holidays, Ramadan, school/wedding season).
- **After 12 months:** churn / "customer has stopped buying" alerts and stock reorder prediction.
