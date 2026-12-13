"""Fixed master data from the Phase 4 handoff (section 8). Pure data, no logic."""

CONTACTS = [  # contact_id, kind, name, person, email
    ("SUP-01", "SUPPLIER", "Sahyadri Foods Pvt Ltd", "R. Kulkarni", "orders@sahyadrifoods.example.com"),
    ("SUP-02", "SUPPLIER", "Konkan Dairy Co-op", "M. Pawar", "dispatch@konkandairy.example.com"),
    ("SUP-03", "SUPPLIER", "Deccan Pharma Distributors", "S. Iyer", "supply@deccanpharma.example.com"),
    ("SUP-04", "SUPPLIER", "Malabar Beverages Ltd", "T. Nair", "sales@malabarbev.example.com"),
    ("SUP-05", "SUPPLIER", "Gangetic Household Products", "A. Sinha", "orders@gangetic.example.com"),
    ("SUP-06", "SUPPLIER", "Aarav Personal Care", "P. Menon", None),  # no email: EXT-01 refusal case
    ("CAR-01", "CARRIER", "Swift Haul Logistics", "D. Patil", "ops@swifthaul.example.com"),
    ("CAR-02", "CARRIER", "Bharat Freight Lines", "K. Reddy", "ops@bharatfreight.example.com"),
    ("CAR-03", "CARRIER", "Metro Express Cargo", "N. Shah", "ops@metroexpress.example.com"),
    ("CAR-04", "CARRIER", "Coastal Couriers", "V. D'Souza", "ops@coastalcouriers.example.com"),
    ("OPS-01", "OPS_MANAGER", "Anita Deshmukh (Operations Manager)", "Anita Deshmukh",
     "anita.deshmukh@copilot-demo.example.com"),
]

CUSTOMERS = [(f"CUS-{i:02d}", n) for i, n in enumerate(
    ["Kalyan Mart", "Sai Provision Stores", "Greenleaf Supermarket", "Om Sai Traders", "Lotus Retail",
     "Shivneri Stores", "Metro Fresh Mart", "Patil and Sons", "Ganesh Kirana", "Urban Basket"], 1)]

DOCKS = [("DOCK-1", "INBOUND"), ("DOCK-2", "INBOUND"), ("DOCK-3", "OUTBOUND"), ("DOCK-4", "OUTBOUND")]

EQUIPMENT = (
    [(f"FLT-{i}", "FORKLIFT", f"Forklift {i}") for i in (1, 2, 3)]
    + [(f"PJ-{i}", "PALLET_JACK", f"Pallet jack {i}") for i in (1, 2, 3, 4)]
    + [(f"DL-{i}", "DOCK_LEVELLER", f"Dock leveller {i}") for i in (1, 2, 3, 4)]
    + [("CNV-1", "CONVEYOR", "Conveyor 1")]
    + [(f"LBL-{i}", "LABEL_PRINTER", f"Label printer {i}") for i in (1, 2)]
)

ZONES = [  # zone_code, zone_type, name
    ("PCK-A", "PICK", "Picking zone A"), ("PCK-B", "PICK", "Picking zone B"),
    ("RSV-A", "RESERVE", "Reserve zone A"), ("RSV-B", "RESERVE", "Reserve zone B"),
    ("STG", "STAGING", "Receiving staging"), ("QTN", "QUARANTINE", "Quarantine"),
    ("DMG", "DAMAGED", "Damaged and disposal"), ("RET", "RETURNS", "Returns"),
    ("HLD", "DISCREPANCY", "Discrepancy hold"), ("DOCK", "DOCK", "Dock area"),
]
FIXED_BINS = {"STG": (6, 600), "QTN": (10, 300), "DMG": (6, 300), "RET": (8, 200), "HLD": (4, 300)}  # count, capacity
RESERVE_ZONES = {"RSV-A": 20, "RSV-B": 20}

# sku_id, name, category, perishable, demand class (F/M/S), avg units per day, supplier, home bin, pick capacity
SKUS = [
    ("SKU-1001", "Basmati Rice 5 kg", "Dry grocery", 0, "F", 45, "SUP-01", "PCK-A-01", 240),
    ("SKU-1002", "Whole Wheat Atta 5 kg", "Dry grocery", 0, "F", 50, "SUP-01", "PCK-A-02", 240),
    ("SKU-1003", "Toor Dal 1 kg", "Dry grocery", 0, "M", 20, "SUP-01", "PCK-A-03", 160),
    ("SKU-1004", "Sunflower Oil 1 L", "Dry grocery", 0, "F", 40, "SUP-01", "PCK-A-04", 200),
    ("SKU-1005", "Masala Tea 250 g", "Dry grocery", 0, "M", 15, "SUP-01", "PCK-A-05", 120),
    ("SKU-1006", "Mango Fruit Drink 1 L", "Beverages", 0, "M", 22, "SUP-04", "PCK-A-06", 180),
    ("SKU-1007", "Packaged Drinking Water 1 L", "Beverages", 0, "F", 60, "SUP-04", "PCK-A-07", 240),
    ("SKU-1008", "Instant Coffee 100 g", "Beverages", 0, "S", 6, "SUP-04", "PCK-A-08", 80),
    ("SKU-1009", "Dish Wash Liquid 500 ml", "Household", 0, "M", 18, "SUP-05", "PCK-A-09", 150),
    ("SKU-1010", "Floor Cleaner 1 L", "Household", 0, "S", 5, "SUP-05", "PCK-A-10", 100),
    ("SKU-1011", "Laundry Detergent 1 kg", "Household", 0, "M", 16, "SUP-05", "PCK-A-11", 140),
    ("SKU-1012", "Herbal Shampoo 200 ml", "Personal care", 0, "M", 14, "SUP-06", "PCK-A-12", 120),
    ("SKU-1013", "Sandalwood Soap 100 g", "Personal care", 0, "F", 42, "SUP-06", "PCK-B-01", 220),
    ("SKU-1014", "Fluoride Toothpaste 150 g", "Personal care", 0, "M", 24, "SUP-06", "PCK-B-02", 160),
    ("SKU-1015", "Hand Sanitiser 100 ml", "Personal care", 0, "S", 4, "SUP-06", "PCK-B-03", 90),
    ("SKU-1016", "UHT Toned Milk 1 L", "Packaged dairy", 1, "F", 55, "SUP-02", "PCK-B-04", 240),
    ("SKU-1017", "Salted Butter 100 g", "Packaged dairy", 1, "M", 18, "SUP-02", "PCK-B-05", 150),
    ("SKU-1018", "Processed Cheese Slices 200 g", "Packaged dairy", 1, "M", 12, "SUP-02", "PCK-B-06", 120),
    ("SKU-1019", "Cow Ghee 500 ml", "Packaged dairy", 1, "M", 9, "SUP-02", "PCK-B-07", 100),
    ("SKU-1020", "Paracetamol 500 mg Strip (10)", "OTC health", 1, "F", 35, "SUP-03", "PCK-B-08", 200),
    ("SKU-1021", "ORS Electrolyte Sachet", "OTC health", 1, "M", 20, "SUP-03", "PCK-B-09", 160),
    ("SKU-1022", "Cough Syrup 100 ml", "OTC health", 1, "S", 6, "SUP-03", "PCK-B-10", 90),
    ("SKU-1023", "Antacid Chewable Tablets Strip", "OTC health", 1, "M", 14, "SUP-03", "PCK-B-11", 140),
    ("SKU-1024", "Vitamin C Tablets Tube (20)", "OTC health", 1, "S", 5, "SUP-03", "PCK-B-12", 80),
]

# staff_id, name, default shift, skills (* = primary), weekly off (0 = Monday)
STAFF = [
    ("EMP-01", "Ravi Naik", "MORNING", "PICKING*,FORKLIFT", 1),
    ("EMP-02", "Shreya Bhatt", "MORNING", "SUPERVISION*,RECEIVING,COUNTING", 2),
    ("EMP-03", "Vikram Joshi", "MORNING", "PACKING*,LOADING,PICKING", 3),
    ("EMP-04", "Nandini Rao", "MORNING", "RECEIVING*,QC,RETURNS,SUPERVISION", 4),
    ("EMP-05", "Karan Mehta", "MORNING", "FORKLIFT*,PICKING,PACKING,LOADING", 0),
    ("EMP-06", "Aditi Sharma", "EVENING", "PICKING*,PACKING", 5),
    ("EMP-07", "Farhan Sheikh", "EVENING", "COUNTING*,SUPERVISION,PICKING", 3),
    ("EMP-08", "Pooja Desai", "EVENING", "PACKING*,LOADING,QC,RETURNS", 4),
    ("EMP-09", "Ravi Chauhan", "EVENING", "FORKLIFT*,PICKING,RECEIVING", 0),
    ("EMP-10", "Meera Kulkarni", "EVENING", "RECEIVING*,SUPERVISION,FORKLIFT", 1),
]