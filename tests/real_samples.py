"""Real records fetched 2026-11-27 from official APIs and feeds, used by tests and the demo.

Sources: Treasury Fiscal Data (Debt to the Penny, MTS table 9), USAspending.gov
top-tier agencies, CoinPaprika tickers, FTC press-release and HSR feeds.
Article-level FTC URLs below were taken from the FTC feed; HSR items link to the
FTC's early-termination list.
"""

DEBT = [
    {"record_date": "2026-11-25", "tot_pub_debt_out_amt": "40770711005867.60", "debt_held_public_amt": "32954740552044.49", "intragov_hold_amt": "7815970453823.11"},
    {"record_date": "2026-11-24", "tot_pub_debt_out_amt": "40793305704796.70", "debt_held_public_amt": "32953125686852.62", "intragov_hold_amt": "7840180017944.08"},
]

# MTS table 9, record_date 2026-10-31 (FY2027 through October): name, month, FYTD, prior FYTD
MTS9 = [
    ("Receipts", None, None, None),
    ("Individual Income Taxes", "186376346288.16", "186376346288.16", "216953161554.12"),
    ("Corporation Income Taxes", "18042284142.96", "18042284142.96", "15068062395.53"),
    ("Social Insurance and Retirement Receipts:", None, None, None),
    ("Employment and General Retirement", "128626348038.47", "128626348038.47", "123852222037.74"),
    ("Unemployment Insurance", "2150345587.93", "2150345587.93", "3400559375.67"),
    ("Other Retirement", "697439823.09", "697439823.09", "538948761.95"),
    ("Excise Taxes", "5929495055.21", "5929495055.21", "5982720469.83"),
    ("Estate and Gift Taxes", "3765792152.82", "3765792152.82", "3720699518.42"),
    ("Customs Duties", "19217228460.18", "19217228460.18", "31353501081.11"),
    ("Miscellaneous Receipts", "4134839053.95", "4134839053.95", "3501473779.33"),
    ("Total", "368940118602.77", "368940118602.77", "404371348973.70"),
    ("Net Outlays", None, None, None),
    ("National Defense", "128878982148.27", "128878982148.27", "99943953334.96"),
    ("International Affairs", "4478544602.39", "4478544602.39", "1949819535.46"),
    ("General Science, Space, and Technology", "3313779291.48", "3313779291.48", "3206540211.58"),
    ("Energy", "1875689497.98", "1875689497.98", "2346520594.60"),
    ("Natural Resources and Environment", "5451587841.93", "5451587841.93", "4512260154.33"),
    ("Agriculture", "17597908130.98", "17597908130.98", "4797587950.06"),
    ("Commerce and Housing Credit", "457491731.71", "457491731.71", "973256074.62"),
    ("Transportation", "12984923519.61", "12984923519.61", "10926073765.58"),
    ("Community and Regional Development", "3595707793.74", "3595707793.74", "3764377866.79"),
    ("Education, Training, Employment, and Social Services", "13717884894.65", "13717884894.65", "21168510358.05"),
    ("Health", "93528269732.70", "93528269732.70", "88107681578.00"),
    ("Medicare", "170045487303.15", "170045487303.15", "150556873730.66"),
    ("Income Security", "58482931628.59", "58482931628.59", "62166085935.48"),
    ("Social Security", "142687221456.78", "142687221456.78", "134135351988.81"),
    ("Veterans Benefits and Services", "54298485848.95", "54298485848.95", "49742717997.75"),
    ("Administration of Justice", "8723223119.63", "8723223119.63", "4698712647.86"),
    ("General Government", "5004583094.96", "5004583094.96", "731899996.42"),
    ("Net Interest", "103076056306.27", "103076056306.27", "90870884147.88"),
    ("Undistributed Offsetting Receipts", "-55195091463.41", "-55195091463.41", "-45895014896.82"),
    ("Total", "773003666480.36", "773003666480.36", "688704092972.07"),
]

AGENCIES = [
    ("Department of Health and Human Services", "HHS", "department-of-health-and-human-services", "3524332883053.65", "3178504574728.37", 0.24919357772465844),
    ("Department of the Treasury", "TREAS", "department-of-the-treasury", "2546273640888.22", "2113980697249.02", 0.18003833902578284),
    ("Department of Defense", "DOD", "department-of-defense", "2243442090821.89", "1721742306829.84", 0.15862615126911797),
    ("Social Security Administration", "SSA", "social-security-administration", "1824894281988.65", "1821908785721.72", 0.12903206087161795),
    ("Department of Homeland Security", "DHS", "department-of-homeland-security", "615957320613.56", "407928320988.35", 0.043552244791472204),
]

CRYPTO = [  # rank, id, symbol, name, price, market cap, 24h %
    (1, "btc-bitcoin", "BTC", "Bitcoin", 59778.877496, 1202639886288, -1.42),
    (2, "eth-ethereum", "ETH", "Ethereum", 1658.770596, 202795731169, -2.34),
    (3, "usdt-tether", "USDT", "Tether", 0.999097, 173859115334, 0.03),
    (4, "bnb-binance-coin", "BNB", "BNB", 553.734943, 72821597059, -0.28),
    (5, "usdc-usd-coin", "USDC", "USDC", 1.000051, 69375870772, 0.00),
    (6, "xrp-xrp", "XRP", "XRP", 0.947886, 60206517305, 0.25),
    (7, "sol-solana", "SOL", "Solana", 71.435594, 42306878232, 0.20),
    (8, "trx-tron", "TRX", "TRON", 0.300610, 28576327135, -1.03),
    (9, "steth-lido-staked-ether", "STETH", "Lido Staked Ether", 1659.726813, 16256026639, -2.28),
    (10, "hype-hyperliquid", "HYPE", "Hyperliquid", 63.194019, 15018111214, 0.29),
    (11, "zec-zcash", "ZEC", "Zcash", 729.696988, 11914688711, 5.00),
    (12, "doge-dogecoin", "DOGE", "Dogecoin", 0.057520, 9861050140, 1.65),
]
CRYPTO_UPDATED = "2026-11-27T23:47:05Z"

FTC_PRESS = [
    ("FTC Grants In Part and Denies In Part Northrop Grumman Petition to Set Aside Order", "2026/11/ftc-grants-part-denies-part-northrop-grumman-petition-set-aside-order", "Wed, 25 Nov 2026 07:00:00 -0500"),
    ("FTC Finalizes Order Resolving Antitrust Concerns Stemming from Beretta, Ruger Stock Purchase Deal", "2026/11/ftc-finalizes-order-resolving-antitrust-concerns-stemming-beretta-ruger-stock-purchase-deal", "Wed, 25 Nov 2026 07:00:00 -0500"),
    ("SHEIN to Pay $100 Million Over Allegations of Deceptive and Unfair Practices", "2026/11/shein-pay-100-million-over-allegations-deceptive-unfair-practices", "Tue, 24 Nov 2026 07:00:00 -0500"),
    ("Ten Additional States Join FTC Lawsuit Alleging Dollar General Charged Consumers More than Advertised for Many Products", None, "Fri, 20 Nov 2026 07:00:00 -0500"),
    ("FTC Takes Enforcement Action Against Safety-Harness Manufacturer for Allegedly False Made in the USA Claims", None, "Tue, 17 Nov 2026 07:00:00 -0500"),
    ("FTC Sues to Block Veterinary Supplies Distributor Covetrus's $3.5 Billion Acquisition of Rival MWI", None, "Fri, 13 Nov 2026 07:00:00 -0500"),
    ("FTC and 17 States Secure $63 Million Settlement with Family Dollar Stores in Price Transparency Win for Consumers", None, "Thu, 12 Nov 2026 07:00:00 -0500"),
    ("Five States Join FTC Lawsuit Alleging Hims and Hers Engaged in Deceptive and Unlawful Privacy Practices", None, "Tue, 10 Nov 2026 07:00:00 -0500"),
    ("FTC Secures Settlement with Stream Auto Outlet, Advancing Price Transparency for Auto-Buying Consumers", None, "Mon, 09 Nov 2026 07:00:00 -0500"),
    ("FTC Action Results in Court Issuing Temporary Restraining Order Halting Phantom Debt Collection Operation", None, "Mon, 09 Nov 2026 07:00:00 -0500"),
]
FTC_HSR = [
    "20270076: Celsius Holdco, LP; Alcanza Clinical Research Holdings, LLC",
    "20270025: BRC Group Holdings, Inc.; Sangoma Technologies Corporation",
    "20270043: PT Danantara Investment Management; HighPeak Energy, Inc.",
    "20270047: Teradyne, Inc.; FormFactor, Inc.",
    "20270052: Hanwha Defense & Energy Corp.; Hanwha Systems Co., Ltd.",
]

# Matching-test input in SEC company_tickers.json format. Tickers are real; CIK numbers and
# titles are typed from memory for testing and are not authoritative.
SEC_TICKERS = {
    "0": {"cik_str": 1133421, "ticker": "NOC", "title": "NORTHROP GRUMMAN CORP /DE/"},
    "1": {"cik_str": 29534, "ticker": "DG", "title": "DOLLAR GENERAL CORP"},
    "2": {"cik_str": 1773751, "ticker": "HIMS", "title": "Hims & Hers Health, Inc."},
    "3": {"cik_str": 97210, "ticker": "TER", "title": "TERADYNE, INC"},
    "4": {"cik_str": 1039399, "ticker": "FORM", "title": "FORMFACTOR INC"},
    "5": {"cik_str": 1792849, "ticker": "HPK", "title": "HighPeak Energy, Inc."},
    "6": {"cik_str": 1140859, "ticker": "COR", "title": "Cencora, Inc."},
    "7": {"cik_str": 95029, "ticker": "RGR", "title": "STURM RUGER & CO INC"},
    "8": {"cik_str": 27419, "ticker": "TGT", "title": "TARGET CORP"},
    "9": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
}
