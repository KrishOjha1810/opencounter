"""Sample catalogue, parties, suppliers and staff for the demo.

SAMPLE DATA: not real prices, case counts or tax rates. With a real Tally,
items, units, rates and GST come from the company's own masters.

Each sellable pack with its own MRP is its own item, the way Tally stores it.
`family` groups the variants a retailer may mean by one word ("Maggi").
`units` maps the words traders use to how many base units they hold, per
item, because one "peti" of Maggi single and one of Maggi 4-pack differ.
`spoken` is how the item is read aloud (Roman Hinglish, also used for TTS).
"""

# (id, tally_name, family, spoken, mrp, mrp_batch, hsn, gst, rate_ex_gst,
#  base_unit, units, aliases, opening_base, lead_days)
ITEMS = [
    # Maggi: the family the demo leads with
    ("maggi-70", "Maggi Masala 70g", "maggi", "Maggi single 15 wala", 15, None,
     "1902", 5, 12.40, "Pcs", {"peti": 96, "dozen": 12, "packet": 1},
     ["maggi single", "maggi 15 wala", "maggi chhota", "maggi 70 gram"], 288, 2),
    ("maggi-4pk", "Maggi Masala 4x70g", "maggi", "Maggi chaar wala pack", 58, None,
     "1902", 5, 48.00, "Pcs", {"peti": 24, "dozen": 12, "packet": 1},
     ["maggi 4 pack", "maggi chaar wala", "maggi 58 wala", "maggi char pack"], 48, 2),
    ("maggi-12pk", "Maggi Masala 12x70g", "maggi", "Maggi 12 wala family pack", 168, None,
     "1902", 5, 139.00, "Pcs", {"peti": 8, "packet": 1},
     ["maggi 12 pack", "maggi family pack", "maggi bada", "maggi 12 wala"], 40, 2),
    ("maggi-special", "Maggi Special Masala 70g", "maggi", "Maggi special 20 wala", 20, None,
     "1902", 5, 16.50, "Pcs", {"peti": 96, "dozen": 12, "packet": 1},
     ["maggi special", "maggi 20 wala"], 0, 3),
    # Parle-G: old and new MRP of the 5 rupee pack sit side by side
    ("parleg-5-old", "Parle-G 5 (old pack)", "parleg", "Parle-G 5 wala purana", 5, "old",
     "1905", 5, 4.10, "Pcs", {"peti": 144, "dozen": 12, "packet": 1},
     ["parle g 5 wala purana", "parle g purana"], 144, 2),
    ("parleg-5-new", "Parle-G 5 (new pack)", "parleg", "Parle-G 5 wala naya", 5, "new",
     "1905", 5, 4.10, "Pcs", {"peti": 144, "dozen": 12, "packet": 1},
     ["parle g 5 wala naya", "parle g naya"], 432, 2),
    ("parleg-10", "Parle-G 10", "parleg", "Parle-G 10 wala", 10, None,
     "1905", 5, 8.30, "Pcs", {"peti": 72, "dozen": 12, "packet": 1},
     ["parle g 10 wala", "parle 10 wala", "parle das wala"], 360, 2),
    ("parleg-20", "Parle-G 20", "parleg", "Parle-G 20 wala", 20, None,
     "1905", 5, 16.60, "Pcs", {"peti": 48, "dozen": 12, "packet": 1},
     ["parle g 20 wala", "parle bees wala"], 96, 2),
    ("parleg-50", "Parle-G Family Pack 50", "parleg", "Parle-G family pack 50 wala", 50, None,
     "1905", 5, 41.50, "Pcs", {"peti": 24, "packet": 1},
     ["parle g family pack", "parle g bada packet", "parle g 50 wala"], 24, 3),
    ("goodday-butter-5", "Good Day Butter 5", "goodday", "Good Day butter 5 wala", 5, None,
     "1905", 5, 4.10, "Pcs", {"peti": 120, "dozen": 12, "packet": 1},
     ["good day butter", "good day 5 wala", "goodday butter"], 240, 3),
    ("goodday-kaju-10", "Good Day Cashew 10", "goodday", "Good Day kaju 10 wala", 10, None,
     "1905", 5, 8.30, "Pcs", {"peti": 72, "dozen": 12, "packet": 1},
     ["good day kaju", "good day 10 wala", "goodday cashew"], 144, 3),
    ("monaco-10", "Monaco 10", "monaco", "Monaco 10 wala", 10, None,
     "1905", 5, 8.30, "Pcs", {"peti": 72, "patti": 12, "dozen": 12, "packet": 1},
     ["monaco", "monaco 10 wala"], 144, 3),
    # Cold drinks
    ("coke-250", "Coca-Cola 250ml", "coke", "Coca-Cola 250 ml chhoti botal", 20, None,
     "2202", 40, 13.10, "Pcs", {"peti": 24, "crate": 24, "botal": 1},
     ["coke chhoti", "coca cola 250", "coke 20 wala", "coke chhoti botal"], 96, 2),
    ("coke-750", "Coca-Cola 750ml", "coke", "Coca-Cola 750 ml", 40, None,
     "2202", 40, 26.20, "Pcs", {"peti": 24, "botal": 1},
     ["coke 750", "coke pauna litre", "coke 40 wala"], 48, 2),
    ("coke-2l", "Coca-Cola 2L", "coke", "Coca-Cola do litre", 99, None,
     "2202", 40, 64.80, "Pcs", {"peti": 9, "botal": 1},
     ["coke 2 litre", "coke do litre", "coke bada"], 18, 2),
    ("thumsup-250", "Thums Up 250ml", "thumsup", "Thums Up 250 ml", 20, None,
     "2202", 40, 13.10, "Pcs", {"peti": 24, "crate": 24, "botal": 1},
     ["thums up", "thumbs up", "thums up 250"], 72, 2),
    ("bisleri-1l", "Bisleri 1L", "bisleri", "Bisleri ek litre", 20, None,
     "2201", 18, 14.40, "Pcs", {"peti": 12, "botal": 1},
     ["bisleri", "bisleri 1 litre", "paani ki botal"], 60, 2),
    # Salt, sugar, staples
    ("tatasalt-1kg", "Tata Salt 1kg", "tatasalt", "Tata namak ek kilo", 28, None,
     "2501", 0, 24.00, "Pcs", {"bora": 25, "packet": 1},
     ["tata namak", "tata salt", "namak", "tata salt 1 kilo"], 150, 2),
    ("tatasalt-lite", "Tata Salt Lite 1kg", "tatasalt", "Tata namak lite", 45, None,
     "2501", 0, 39.00, "Pcs", {"bora": 25, "packet": 1},
     ["tata salt lite", "tata namak lite"], 25, 3),
    ("sugar-kg", "Sugar Loose", "sugar", "cheeni", 46, None,
     "1701", 5, 42.00, "Kg", {"bora": 50, "kilo": 1, "kg": 1},
     ["cheeni", "chini", "sugar", "shakkar"], 500, 2),
    ("aashirvaad-10", "Aashirvaad Atta 10kg", "aashirvaad", "Aashirvaad atta das kilo", 480, None,
     "1101", 5, 440.00, "Pcs", {"katta": 1, "bag": 1, "packet": 1},
     ["aashirvaad", "ashirwad atta", "aata 10 kilo", "aashirvaad 10 kilo"], 20, 3),
    ("fortune-soya-1l", "Fortune Soya Oil 1L Pouch", "fortune", "Fortune soya ek litre pouch", 150, None,
     "1507", 5, 138.00, "Pcs", {"peti": 10, "pouch": 1, "packet": 1},
     ["fortune soya", "fortune 1 litre", "fortune pouch"], 40, 3),
    ("tatatea-250", "Tata Tea Gold 250g", "tatatea", "Tata Tea Gold 250 gram", 160, None,
     "0902", 5, 146.00, "Pcs", {"dozen": 12, "peti": 48, "packet": 1},
     ["tata tea", "tata tea gold", "tata chai"], 36, 3),
    # Detergents and soaps
    ("surf-1kg", "Surf Excel Easy Wash 1kg", "surf", "Surf Excel ek kilo", 152, None,
     "3402", 18, 123.00, "Pcs", {"peti": 20, "packet": 1},
     ["surf excel 1 kilo", "surf 1 kilo", "surf excel kilo wala"], 40, 3),
    ("surf-500", "Surf Excel Easy Wash 500g", "surf", "Surf Excel aadha kilo", 76, None,
     "3402", 18, 61.50, "Pcs", {"peti": 40, "packet": 1},
     ["surf aadha kilo", "surf 500", "surf excel 500 gram"], 80, 3),
    ("wheel-1kg", "Wheel 1kg", "wheel", "Wheel ek kilo", 70, None,
     "3402", 18, 56.70, "Pcs", {"bora": 30, "peti": 30, "packet": 1},
     ["wheel", "wheel 1 kilo", "wheel powder"], 60, 3),
    ("ghadi-5kg", "Ghadi Detergent 5kg", "ghadi", "Ghadi paanch kilo", 300, None,
     "3402", 18, 243.00, "Pcs", {"packet": 1, "piece": 1},
     ["ghadi", "ghadi 5 kilo", "ghari"], 20, 3),
    ("vim-bar-10", "Vim Bar 10", "vim", "Vim bar 10 wala", 10, None,
     "3405", 18, 8.10, "Pcs", {"box": 48, "dozen": 12, "piece": 1},
     ["vim bar", "vim 10 wala", "vim"], 192, 3),
    ("rin-bar", "Rin Bar 150g", "rin", "Rin sabun", 15, None,
     "3401", 18, 12.10, "Pcs", {"dozen": 12, "peti": 100, "piece": 1},
     ["rin sabun", "rin bar", "rin"], 120, 3),
    ("lux-pink", "Lux Rose 100g", "lux", "Lux gulabi", 35, None,
     "3401", 5, 31.50, "Pcs", {"dozen": 12, "peti": 72, "piece": 1},
     ["lux gulabi", "lux pink", "lux rose", "lux"], 72, 3),
    ("lifebuoy-small", "Lifebuoy Total 56g", "lifebuoy", "Lifebuoy chhota", 10, None,
     "3401", 5, 9.00, "Pcs", {"dozen": 12, "peti": 144, "piece": 1},
     ["lifebuoy chhota", "lifebuoy chota", "lifebuoy 10 wala"], 144, 3),
    ("dettol-75", "Dettol Soap 75g", "dettol", "Dettol sabun 75 gram", 40, None,
     "3401", 5, 36.00, "Pcs", {"dozen": 12, "peti": 72, "piece": 1},
     ["dettol sabun", "dettol soap", "dettol 75 gram"], 48, 3),
    ("clinicplus-1", "Clinic Plus Sachet Rs 1", "clinicplus", "Clinic Plus ek rupaye wala", 1, None,
     "3305", 5, 0.86, "Pcs", {"ladi": 16, "box": 960, "pouch": 1},
     ["clinic plus", "clinic plus 1 rupaye", "clinic plus pouch", "clinic plus ladi"], 960, 3),
    ("colgate-20", "Colgate Strong Teeth 20", "colgate", "Colgate 20 wala", 20, None,
     "3306", 5, 18.00, "Pcs", {"dozen": 12, "peti": 144, "piece": 1},
     ["colgate 20 wala", "lal colgate chhota", "colgate chhota"], 144, 3),
    ("colgate-60", "Colgate Strong Teeth 60", "colgate", "Colgate 60 wala", 60, None,
     "3306", 5, 54.00, "Pcs", {"dozen": 12, "peti": 72, "piece": 1},
     ["colgate 60 wala", "colgate bada"], 36, 3),
    # Snacks and confectionery
    ("lays-blue-10", "Lay's Magic Masala 10", "lays", "Lays neela 10 wala", 10, None,
     "2005", 5, 8.30, "Pcs", {"ladi": 12, "peti": 60, "packet": 1},
     ["lays nila", "lays neela", "lays blue", "lays 10 wala", "lays magic masala"], 120, 2),
    ("kurkure-5", "Kurkure Masala Munch 5", "kurkure", "Kurkure 5 wala", 5, None,
     "1904", 5, 4.10, "Pcs", {"ladi": 12, "peti": 96, "packet": 1},
     ["kurkure", "kurkure 5 wala"], 192, 2),
    ("bhujia-200", "Haldiram Bhujia 200g", "haldiram", "Haldiram bhujia 200 gram", 55, None,
     "2106", 5, 47.00, "Pcs", {"dozen": 12, "packet": 1},
     ["haldiram bhujia", "haldi ram bhujia", "bhujia"], 48, 3),
    ("eclairs-jar", "Cadbury Eclairs Jar", "eclairs", "Eclairs jar", 200, None,
     "1806", 5, 172.00, "Jar", {"jar": 1, "dibba": 1},
     ["eclairs", "eclair", "ekler"], 12, 4),
    ("pulse-jar", "Pulse Candy Jar", "pulse", "Pulse jar", 200, None,
     "1704", 5, 172.00, "Jar", {"jar": 1, "dibba": 1},
     ["pulse", "pulse toffee"], 10, 4),
]

PARTIES = [
    # id, tally_name, display, spoken, phone, credit_limit, outstanding
    ("gupta", "Gupta Kirana Store", "Gupta Kirana Store", "Gupta ji",
     "+910000000101", 50000, 12000),
    ("sharma", "Sharma General Store", "Sharma General Store", "Sharma ji",
     "+910000000102", 30000, 27500),
    ("jaiambe", "Jai Ambe Kirana", "Jai Ambe Kirana", "Jai Ambe Kirana",
     "+910000000103", 25000, 4000),
    ("verma", "Verma Provision Store", "Verma Provision Store", "Verma ji",
     "+910000000104", 40000, 0),
]

# Each party's habits: what they picked last time in a family. This is what
# "pichhli baar 12 wala liya tha" is built from (the seed writes past orders).
HABITS = {
    "gupta": {"maggi": "maggi-12pk", "parleg": "parleg-10", "coke": "coke-250",
              "colgate": "colgate-20"},     # Surf: see HABIT_CYCLES
    "sharma": {"maggi": "maggi-70", "parleg": "parleg-5-old", "coke": "coke-750",
               "surf": "surf-500"},
    "jaiambe": {"maggi": "maggi-4pk", "parleg": "parleg-5-new"},
    "verma": {"maggi": "maggi-70", "parleg": "parleg-20"},
}

# Regular buys for the habit reminder (app/orders/habits.py): party ->
# [(item_id, every N days, how many past buys, last buy N days ago, qty, unit)].
# Gupta takes 1 peti of Surf 1kg every week; the last one was 9 days ago, so
# the read-back can say "har hafte lete ho, 9 din ho gaye".
HABIT_CYCLES = {
    "gupta": [("surf-1kg", 7, 4, 9, 1, "peti")],
}

# Demo trade schemes (SAMPLE DATA): (item_id, buy_qty, buy_unit, free_item_id,
# free_qty, free_unit, label). Free goods go on the bill at rate 0.
SCHEMES = [
    ("parleg-10", 10, "peti", "parleg-10", 1, "peti",
     "Parle-G 10 wala: 10 peti par 1 peti free"),
    ("kurkure-5", 1, "peti", "kurkure-5", 1, "ladi",
     "Kurkure 5 wala: 1 peti par 1 ladi free"),
    ("coke-250", 2, "peti", "thumsup-250", 2, "botal",
     "Coca-Cola 250 ml: 2 peti par 2 botal Thums Up free"),
]

SUPPLIERS = [
    # id, tally_name, display, gstin (obviously fake)
    ("ganesh", "Shree Ganesh Agencies", "Shree Ganesh Agencies (Nestle)", "27AAAAA0000A1Z0"),
    ("mahalaxmi", "Mahalaxmi Traders", "Mahalaxmi Traders (Parle)", "27BBBBB0000B1Z0"),
    ("omsai", "Om Sai Enterprises", "Om Sai Enterprises (HUL)", "27CCCCC0000C1Z0"),
    ("coolcorp", "Cool Beverages Distributor", "Cool Beverages (Coca-Cola)", "27DDDDD0000D1Z0"),
]

STAFF = [
    # phone, name, role
    ("+910000000001", "Ramesh (malik)", "owner"),
    ("+910000000002", "Suresh (munshi)", "staff"),
]

COMPANY = {
    "name": "Demo Wholesale Traders",
    "state": "Maharashtra",
    "tally_company": "Demo Wholesale Traders",
}

# How each item and party is SPOKEN by the Hindi voice (Devanagari, because
# the Hindi TTS voice reads Devanagari, not Roman Hinglish).
SPOKEN_HI = {
    "maggi-70": "मैगी सिंगल पंद्रह वाला", "maggi-4pk": "मैगी चार वाला पैक",
    "maggi-12pk": "मैगी बारह वाला फैमिली पैक", "maggi-special": "मैगी स्पेशल बीस वाला",
    "parleg-5-old": "पारले जी पाँच वाला पुराना", "parleg-5-new": "पारले जी पाँच वाला नया",
    "parleg-10": "पारले जी दस वाला", "parleg-20": "पारले जी बीस वाला",
    "parleg-50": "पारले जी फैमिली पैक पचास वाला",
    "goodday-butter-5": "गुड डे बटर पाँच वाला", "goodday-kaju-10": "गुड डे काजू दस वाला",
    "monaco-10": "मोनाको दस वाला",
    "coke-250": "कोका कोला ढाई सौ एम एल छोटी बोतल", "coke-750": "कोका कोला साढ़े सात सौ एम एल",
    "coke-2l": "कोका कोला दो लीटर", "thumsup-250": "थम्स अप ढाई सौ एम एल",
    "bisleri-1l": "बिसलेरी एक लीटर",
    "tatasalt-1kg": "टाटा नमक एक किलो", "tatasalt-lite": "टाटा नमक लाइट",
    "sugar-kg": "चीनी", "aashirvaad-10": "आशीर्वाद आटा दस किलो",
    "fortune-soya-1l": "फॉर्च्यून सोया एक लीटर पाउच", "tatatea-250": "टाटा टी गोल्ड ढाई सौ ग्राम",
    "surf-1kg": "सर्फ एक्सेल एक किलो", "surf-500": "सर्फ एक्सेल आधा किलो",
    "wheel-1kg": "व्हील एक किलो", "ghadi-5kg": "घड़ी पाँच किलो",
    "vim-bar-10": "विम बार दस वाला", "rin-bar": "रिन साबुन",
    "lux-pink": "लक्स गुलाबी", "lifebuoy-small": "लाइफबॉय छोटा",
    "dettol-75": "डेटॉल साबुन", "clinicplus-1": "क्लिनिक प्लस एक रुपये वाला",
    "colgate-20": "कोलगेट बीस वाला", "colgate-60": "कोलगेट साठ वाला",
    "lays-blue-10": "लेज़ नीला दस वाला", "kurkure-5": "कुरकुरे पाँच वाला",
    "bhujia-200": "हल्दीराम भुजिया दो सौ ग्राम", "eclairs-jar": "एक्लेयर्स जार",
    "pulse-jar": "पल्स जार",
}
PARTY_HI = {"gupta": "गुप्ता जी", "sharma": "शर्मा जी", "jaiambe": "जय अंबे किराना",
            "verma": "वर्मा जी"}
UNIT_HI = {"peti": "पेटी", "dozen": "दर्जन", "ladi": "लड़ी", "patti": "पट्टी",
           "bora": "बोरा", "packet": "पैकेट", "botal": "बोतल", "jar": "जार",
           "dibba": "डिब्बा", "box": "बॉक्स", "katta": "कट्टा", "bag": "बैग",
           "crate": "क्रेट", "kilo": "किलो", "kg": "किलो", "piece": "पीस",
           "pouch": "पाउच", "pcs": "पीस"}
