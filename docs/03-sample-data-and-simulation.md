# 03 — Sample Data & World Simulation (Assignment §5 & §8.3)

All data in Warehouse Manager Copilot is **100% synthetic and fictional** (`NFR-12`). Every table across the four simulated systems (**WMS**, **ERP**, **TMS**, **HR**) is seeded deterministically relative to the configured business date (`Asia/Kolkata`) via [`backend/app/seed.py`](../backend/app/seed.py) and manipulated cleanly mid-demo via [`backend/app/cli.py`](../backend/app/cli.py).

Because SQLite database binaries (`*.db`) are excluded from version control (`.gitignore`), a complete static snapshot of the `demo` seed (`--clock 2026-12-16T09:30:00Z --days 21 --rng-seed 42`) is committed in [`sample_data/`](../sample_data/) as **43 CSV files + 2 JSON summaries (`431,233` bytes total)**.

---

## 1. Simulated Facility & Master Data

### 1.1 Facility Layout: `WH-01` & `WH-02`
- **`WH-01` (Main Fulfillment Hub, `Asia/Kolkata`):** `98` physical bins across **10 zones** (`D29`):
  - *Sellable Zones (counted toward `INS-05` fullness):* **`PCK-A`** (`Pick Zone A`, `PICK`), **`PCK-B`** (`Pick Zone B`, `PICK`), **`RSV-A`** (`Reserve Zone A`, `RESERVE`), **`RSV-B`** (`Reserve Zone B`, `RESERVE`).
  - *Held / Operational Zones (reported separately in `held_zones` per `D8`):* **`STG`** (`Receiving & Staging`, `STAGING`), **`QTN`** (`Quarantine`, `QUARANTINE`), **`DMG`** (`Damaged & Disposal`, `DAMAGED`), **`HLD`** (`Discrepancy Hold`, `DISCREPANCY`), **`RET`** (`Returns`, `RETURNS`), and **`DOCK`** (`Dock Area`, `DOCK`).
- **`WH-02` (Backup Storage Facility):** Modeled via `wms_wh2_stock` (`24` SKU rows) exclusively as source/destination for `ACT-20` inter-warehouse transfers (`D6`, `D30`).
- **4 Directional Docks (`tms_dock`):** `DOCK-1` (`INBOUND`), `DOCK-2` (`INBOUND`), `DOCK-3` (`OUTBOUND`), `DOCK-4` (`OUTBOUND`), guarded by database direction triggers (`trg_apt_dock_dir`, `trg_slot_dock_dir`).

### 1.2 Product Catalog (`24` SKUs across `5` Categories)

| SKU ID | Name | Category | Perishable | Min Level | Primary Supplier |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `SKU-1001` | Basmati Rice 5 kg | Dry grocery | No | 315 | `SUP-01` |
| `SKU-1002` | Whole Wheat Atta 5 kg | Dry grocery | No | 350 | `SUP-01` |
| `SKU-1003` | Toor Dal 1 kg | Dry grocery | No | 140 | `SUP-01` |
| `SKU-1004` | Sunflower Oil 1 L | Dry grocery | No | 280 | `SUP-01` |
| `SKU-1005` | Masala Tea 250 g | Dry grocery | No | 105 | `SUP-01` |
| `SKU-1006` | Mango Fruit Drink 1 L | Beverages | No | 154 | `SUP-04` |
| `SKU-1007` | Packaged Drinking Water 1 L | Beverages | No | 420 | `SUP-04` |
| `SKU-1008` | Instant Coffee 100 g | Beverages | No | 42 | `SUP-04` |
| `SKU-1009` | Dish Wash Liquid 500 ml | Household | No | 126 | `SUP-05` |
| `SKU-1010` | Floor Cleaner 1 L | Household | No | 35 | `SUP-05` |
| `SKU-1011` | Laundry Detergent 1 kg | Household | No | 112 | `SUP-05` |
| `SKU-1012` | Herbal Shampoo 200 ml | Personal care | No | 98 | `SUP-06` |
| `SKU-1013` | Sandalwood Soap 100 g | Personal care | No | 294 | `SUP-06` |
| `SKU-1014` | Fluoride Toothpaste 150 g | Personal care | No | 168 | `SUP-06` |
| `SKU-1015` | Hand Sanitiser 100 ml | Personal care | No | 28 | `SUP-06` |
| `SKU-1016` | UHT Toned Milk 1 L | Packaged dairy | Yes | 385 | `SUP-02` |
| `SKU-1017` | Salted Butter 100 g | Packaged dairy | Yes | 126 | `SUP-02` |
| `SKU-1018` | Processed Cheese Slices 200 g | Packaged dairy | Yes | 84 | `SUP-02` |
| `SKU-1019` | Cow Ghee 500 ml | Packaged dairy | Yes | 63 | `SUP-02` |
| `SKU-1020` | Paracetamol 500 mg Strip (10) | OTC health | Yes | 245 | `SUP-03` |
| `SKU-1021` | ORS Electrolyte Sachet | OTC health | Yes | 140 | `SUP-03` |
| `SKU-1022` | Cough Syrup 100 ml | OTC health | Yes | 42 | `SUP-03` |
| `SKU-1023` | Antacid Chewable Tablets Strip | OTC health | Yes | 98 | `SUP-03` |
| `SKU-1024` | Vitamin C Tablets Tube (20) | OTC health | Yes | 35 | `SUP-03` |

### 1.3 Fictional Staff Roster (`10` Staff Across `2` Shifts, `D10` / `D25` / `D32`)

Every worker has **1 primary skill** (`*`, carrying their `7.0h` shift capacity budget in `INS-09`) plus up to `3` secondary skills (`31` total rows in `hr_staff_skill`):

| Staff ID | Name | Shift | Weekly Off (`dow`) | Skills (`*` = Primary) |
| :--- | :--- | :--- | :---: | :--- |
| `EMP-01` | Ravi Naik | `MORNING` (`06:00–14:00`) | 1 | `PICKING*`, `FORKLIFT` |
| `EMP-02` | Shreya Bhatt | `MORNING` | 2 | `SUPERVISION*`, `RECEIVING`, `COUNTING` |
| `EMP-03` | Vikram Joshi | `MORNING` | 3 | `PACKING*`, `PICKING`, `LOADING` |
| `EMP-04` | Nandini Rao | `MORNING` | 4 | `RECEIVING*`, `QC`, `RETURNS`, `SUPERVISION` |
| `EMP-05` | Karan Mehta | `MORNING` | 0 | `FORKLIFT*`, `PICKING`, `PACKING`, `LOADING` |
| `EMP-06` | Aditi Sharma | `EVENING` (`14:00–22:00`) | 5 | `PICKING*`, `PACKING` |
| `EMP-07` | Farhan Sheikh | `EVENING` | 3 | `COUNTING*`, `PICKING`, `SUPERVISION` |
| `EMP-08` | Pooja Desai | `EVENING` | 4 | `PACKING*`, `LOADING`, `QC`, `RETURNS` |
| `EMP-09` | Ravi Chauhan | `EVENING` | 0 | `FORKLIFT*`, `RECEIVING`, `PICKING` |
| `EMP-10` | Meera Kulkarni | `EVENING` | 1 | `RECEIVING*`, `FORKLIFT`, `SUPERVISION` |

*(Note `UJ-05`: Two employees named **Ravi** (`EMP-01` Morning, `EMP-09` Evening) intentionally test shift/name disambiguation.)*

### 1.4 External Contacts (`11`) & Customers (`10`)

- **Carriers (`tms_contact`):** `CAR-01` Swift Haul Logistics (`D. Patil`), `CAR-02` Bharat Freight Lines (`K. Reddy`), `CAR-03` Metro Express Cargo (`N. Shah`), `CAR-04` Coastal Couriers (`V. D'Souza`).
- **Operations Manager:** `OPS-01` Anita Deshmukh (`anita.deshmukh@copilot-demo.example.com`).
- **Suppliers:** `SUP-01` Sahyadri Foods Pvt Ltd, `SUP-02` Konkan Dairy Co-op, `SUP-03` Deccan Pharma Distributors, `SUP-04` Malabar Beverages Ltd, `SUP-05` Gangetic Household Products, **`SUP-06` Aarav Personal Care (`email = NULL` intentionally to test `EXT-01` missing-email block)**.
- **Customers (`erp_customer`):** `CUS-01` Kalyan Mart, `CUS-02` Sai Provision Stores, `CUS-03` Greenleaf Supermarket, `CUS-04` Om Sai Traders, `CUS-05` Lotus Retail, `CUS-06` Shivneri Stores, `CUS-07` Metro Fresh Mart, `CUS-08` Patil and Sons, `CUS-09` Ganesh Kirana, `CUS-10` Urban Basket.

### 1.5 Threshold & Policy Settings (`sys_setting` — `15` Rows)

`ageing_days=60`, `slow_days=14`, `near_expiry_days=30`, `near_full_pct=85`, `order_risk_hours=4`, `recount_pct=10`, `warn_util_pct=85`, `op_start=06:00`, `op_end=22:00`, `slot_min_min=30`, `slot_max_min=120`, `slot_step_min=30`, `ops_manager_contact=OPS-01`, `timezone=Asia/Kolkata`, `clock_override=""`.

---

## 2. Seed Profiles & Verification Counts

Seeding accepts `--profile demo|clean|test`, `--days` (default `21`), `--rng-seed` (default `42`), optional `--date`, and `--clock`. Running against `--clock 2026-12-16T09:30:00Z` (`days=21`, `rng_seed=42`) yields:

| Metric / Check | `demo` Profile | `clean` Profile | `test` Profile |
| :--- | :---: | :---: | :---: |
| **SKUs (`wms_sku`)** | 24 | 24 | 24 |
| **Staff (`hr_staff`)** | 10 | 10 | 10 |
| **Batches (`wms_batch`)** | 170 | 132 | 5 |
| **Ledger Movements (`wms_movement`)** | 1,635 | 1,578 | 14 |
| **Outbound Orders (`erp_order`)** | 587 | 551 | 3 |
| **Inbound Deliveries (`tms_delivery`)** | 103 | 103 | 2 |
| **Non-Empty Application Tables** | 43 / 54 | 33 / 54 | 33 / 54 |
| **`T-ROSTER` (Headcount & skills valid)** | `True` | `True` | `True` |
| **`T-RECON` (Opening + ledger == stock)** | `True` | `True` | `True` |
| **`T-CAP` (No active bin over capacity)** | `True` | `True` | `True` |
| **`T-REF` (Zero orphan foreign keys)** | `True` | `True` | `True` |
| **`T-DUP` (Zero duplicate open work/slots)** | `True` | `True` | `True` |
| **`T-COVER` (Insight scenario coverage)** | `True` | `True` | `True` |

### What Each Profile Tests (`D31`)
- **`demo`:** Healthy 21-day operational history **plus ordinary pinned edge cases** designed to trigger all 10 insights cleanly (`INS-01` overdue & missing-ETA deliveries, `INS-03` 5 outbound risk modes + `NULL` cutoff order, `INS-04` stock-out on `Cow Ghee` + 6 low pick bins, `INS-05` `RSV-B` at `90.0%` & `PCK-A` at `87.0%` + `QTN` at `90.0%` separated into `held_zones`, `INS-06` 2 expired batches + near-expiry + ageing + missing expiry/receipt dates, `INS-07` `-10%`/`-6%`/`-5%` cycle count variances, `INS-08` `missing_data` when `EMP-09` has `0` pick hours, `INS-09` evening leave, `INS-10` `CRITICAL` safety ticket `TKT-000001`).
- **`clean`:** Healthy balanced warehouse where `INS-01`, `INS-03`, `INS-05`, and `INS-07` report `status="empty"` with `0` exceptions (`UJ-13`), verifying the copilot states the rule without fabricating alerts.
- **`test`:** Ultra-minimal deterministic fixture (`5` batches, `14` movements, `3` orders, `2` deliveries) for isolated unit assertions.

---

## 3. Browsable `sample_data/` Snapshot

The [`sample_data/`](../sample_data/) directory holds a full static dump generated from `demo` (`2026-12-16T09:30:00Z`, `days=21`, `rng_seed=42`):
- **43 CSV files** (one per populated table in `demo`, including `erp_*.csv`, `hr_*.csv`, `tms_*.csv`, `wms_*.csv`, `task_*.csv`, `sys_setting.csv`, `sys_counter.csv`, `sys_clock.csv`).
- [`sample_data/sample_summary.json`](../sample_data/sample_summary.json) — exact row counts and `verify_seed()` results across `clean`, `test`, and `demo`.
- [`sample_data/demo_insights_snapshot.json`](../sample_data/demo_insights_snapshot.json) — full JSON outputs of `INS-01` through `INS-10` on the `demo` snapshot.

---

## 4. `worldsim` External Event Simulator CLI (`app.cli`)

During evaluation or live walkthroughs, managers can inject realistic floor and external events against `warehouse.db` without hand-editing SQL (`D31`, `UJ-12`, `UJ-22`, `UJ-23`):

```powershell
$env:PYTHONPATH = "backend"

# 1. Seed or reset database cleanly
python -m app.cli seed --profile demo --days 21 --rng-seed 42
python -m app.cli reset --profile clean

# 2. Simulate external world events
python -m app.cli worldsim arrive-delivery
python -m app.cli worldsim new-order --sku SKU-1001 --qty 25 --priority URGENT --hours 2
python -m app.cli worldsim receive-return --sku SKU-1001 --qty 5 --reason DAMAGED
python -m app.cli worldsim log-hours --staff EMP-01 --activity PICK --hours-logged 4.5
python -m app.cli worldsim set-leave --staff EMP-09
python -m app.cli worldsim complete-pick
```

All `worldsim` commands support `--date YYYY-MM-DD`, `--ref`, `--customer`, `--sku`, `--qty`, `--priority`, `--hours`, `--reason`, `--staff`, `--activity`, `--hours-logged`, and `--work-date` options (`python -m app.cli worldsim --help`).
