import os
import json
import logging
import sqlite3
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib import request as urlrequest
from urllib.error import URLError, HTTPError
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    ContextTypes,
    CommandHandler,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

# Load environment variables
load_dotenv()
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

if not TELEGRAM_TOKEN:
    raise ValueError("❌ ERROR: TELEGRAM_TOKEN is missing from your environment variables!")

# Enable logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)

# --- DATABASE SETUP ---
def init_db():
    conn = sqlite3.connect("pharmacy_bot.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            username TEXT,
            message TEXT,
            response TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def log_interaction(user_id, username, message, response):
    conn = sqlite3.connect("pharmacy_bot.db")
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO chat_history (user_id, username, message, response)
        VALUES (?, ?, ?, ?)
    """, (user_id, username, message, response))
    conn.commit()
    conn.close()

# --- MEDICAL & TRIAGE DATABASE ---
RED_FLAGS = [
    "chest pain", "difficulty breathing", "shortness of breath", "severe abdominal pain",
    "coughing blood", "coughing up blood", "vomiting blood", "blood in stool",
    "diarrhoea with blood", "black stool", "rectal bleeding", "blood in urine",
    "stiff neck", "sudden weakness", "sudden weakness on one side", "fainting",
    "seizure", "unconscious", "convulsion", "temporary loss of vision",
    "partial loss of vision", "blue lips", "inability to urinate",
    "feeling suffocated when lying down", "unusual sweating with chest discomfort"
]

SYMPTOM_DB = {
    "malaria": {
        "keywords": [
            "malaria", "bitter taste", "bitter mouth", "yellow eyes",
            "chills and fever", "fever with chills", "fever that comes and goes",
            "fever after travelling", "fever with body weakness", "fever with headache",
            "fever with joint pain", "fever with muscle pain"
        ],
        "condition": "Suspected Malaria / Febrile Illness",
        "otc_drugs": [
            "Artemether-Lumefantrine (ACT - confirm with RDT/microscopy test first)",
            "Paracetamol (500mg - 1000mg for fever and body aches)",
            "Oral Rehydration Salts (ORS) & Vitamin C"
        ],
        "advice": "Get a rapid malaria diagnostic test (RDT) or blood smear before starting antimalarials when possible. Stay hydrated, rest, eat light meals, and avoid taking Ibuprofen on an empty stomach."
    },
    "jedi": {
        "keywords": [
            "jedi", "jedi-jedi", "jedi jedi", "pile", "piles",
            "hemorrhoid", "hemorrhoids", "haemorrhoids", "anal pain",
            "anal itching", "anal swelling", "anal burning after passing stool",
            "anal pain when sitting", "anal pain during wiping",
            "lump around the anus", "swelling around the anus",
            "rectal pain", "rectal discharge", "feeling of pressure in the rectum",
            "constipation", "hard stool", "very hard stool", "small pellet-like stool",
            "difficulty passing stool", "painful straining during bowel movement",
            "feeling of incomplete evacuation", "incomplete bowel movement",
            "constipation with bloating", "constipation with abdominal pain",
            "constipation lasting several days"
        ],
        "condition": "Hemorrhoids (Jedi / Pile) & Constipation",
        "otc_drugs": [
            "Soothing hemorrhoid cream or suppositories (e.g., hydrocortisone/bismuth/zinc oxide)",
            "Lactulose syrup or Bisacodyl (short-term constipation relief)",
            "Psyllium husk / dietary fiber supplements"
        ],
        "advice": "Drink plenty of water, eat high-fiber foods (fruits, vegetables, whole grains, legumes), avoid straining during bowel movements, and take warm sitz baths for comfort."
    },
    "head_neuro": {
        "keywords": [
            "headache", "head ache", "head pain", "migraine", "severe headache",
            "mild headache", "head pressure", "dizziness", "lightheadedness",
            "vertigo", "memory loss", "forgetfulness", "confusion",
            "difficulty concentrating", "brain fog", "tingling sensation",
            "numbness", "facial numbness", "facial pain",
            "burning sensation in the head", "sensitivity to light",
            "throbbing headache", "pulsating headache", "sharp head pain",
            "dull head pain", "pressure behind the eyes",
            "pain at the back of the head", "pain on one side of the head",
            "pain around the temples", "pain at the top of the head",
            "headache after waking up", "headache after eating",
            "headache after exercise", "headache when bending down",
            "headache with nausea", "headache with vomiting",
            "headache with dizziness", "headache with fever",
            "headache with neck pain", "headache with sensitivity to sound",
            "headache that gets worse at night", "feeling of spinning around",
            "feeling like the room is moving", "unsteady when walking",
            "loss of coordination", "trouble maintaining balance", "shaking hands",
            "hand tremors", "leg tremors", "body trembling",
            "involuntary muscle movements", "muscle twitching",
            "facial muscle twitching", "eyelid spasms",
            "leg jerking during sleep", "burning sensation in feet",
            "burning sensation in hands", "pins and needles in fingers",
            "pins and needles in toes", "tingling in the legs",
            "tingling in the arms", "electric shock sensation in the body",
            "reduced sensation in fingers", "reduced sensation in toes",
            "weak grip strength", "difficulty holding objects",
            "difficulty remembering names", "difficulty remembering recent events",
            "repeatedly forgetting things", "feeling mentally slow",
            "difficulty finding words", "poor concentration"
        ],
        "condition": "Headache / Neurological or Vestibular Discomfort",
        "otc_drugs": [
            "Paracetamol (500mg - 1000mg)",
            "Ibuprofen (200mg - 400mg with food)",
            "Meclizine or Dimenhydrinate (for mild motion/vestibular dizziness, if appropriate)"
        ],
        "advice": "Rest in a quiet, dimly lit room, drink water, limit screen strain, and stand up slowly from sitting or lying positions. Seek urgent care for sudden severe headache, confusion, or focal weakness."
    },
    "eye": {
        "keywords": [
            "eye pain", "red eyes", "itchy eyes", "watery eyes", "dry eyes",
            "blurred vision", "double vision", "poor night vision", "eye swelling",
            "swollen eyelids", "eye discharge", "burning eyes", "eye irritation",
            "eye strain", "sensitivity to sunlight", "floaters in vision",
            "flashing lights in vision", "difficulty seeing clearly",
            "bloodshot eyes", "eye twitching", "redness around the eyes",
            "pain behind the eyeball", "pain when moving the eyes",
            "swollen area around the eyes", "puffy eyes in the morning",
            "sticky eyes after waking up", "crust around the eyelashes",
            "yellow discharge from the eyes", "green discharge from the eyes",
            "excessive blinking", "feeling something inside the eye",
            "foreign body sensation in the eye", "watery eyes when outdoors",
            "eyes watering in bright light", "difficulty focusing on objects",
            "eye pain when reading", "eye pain when using a phone",
            "eye fatigue after screen use", "dark circles around the eyes",
            "drooping eyelid", "one eye appears swollen",
            "one eye appears smaller", "cloudy vision",
            "seeing halos around lights", "seeing zigzag lines",
            "red spot in the white of the eye",
            "discomfort when wearing contact lenses", "difficulty opening the eyes"
        ],
        "condition": "Eye Irritation / Dryness or Allergic Strain",
        "otc_drugs": [
            "Preservative-free lubricating artificial tears",
            "Antihistamine eye drops (for itchy/allergic eyes)",
            "Sterile saline eye rinse"
        ],
        "advice": "Avoid rubbing your eyes, remove contact lenses until evaluated, rest from screens, and use a clean cool or warm compress. See an eye specialist promptly for vision changes, severe eye pain, or thick pus."
    },
    "ent_catarrh": {
        "keywords": [
            "catarrh", "catarch", "ear pain", "earache", "ringing in the ears",
            "blocked ears", "ear discharge", "hearing loss", "itchy ears",
            "sore throat", "throat pain", "difficulty swallowing",
            "pain when swallowing", "hoarse voice", "loss of voice",
            "runny nose", "blocked nose", "nasal congestion", "sneezing",
            "frequent sneezing", "nosebleed", "loss of smell",
            "pressure inside the ears", "popping sound in the ears",
            "clicking sound in the ears", "crackling sound in the ears",
            "ear fullness", "feeling water inside the ear",
            "reduced hearing in one ear", "reduced hearing in both ears",
            "pain behind the ear", "swelling behind the ear",
            "ear pain when chewing", "ear pain when swallowing",
            "ear pain after swimming", "itching inside the ear canal",
            "fluid leaking from the ear", "bloody ear discharge",
            "feeling of movement inside the ear", "sensitivity to loud sounds",
            "pain caused by loud sounds", "pressure in the forehead",
            "pressure around the nose", "pain around the cheekbones",
            "pain around the eyebrows", "nasal dryness",
            "dryness inside the nostrils", "nasal itching",
            "burning inside the nose", "frequent nose blockage",
            "one nostril blocked", "both nostrils blocked",
            "thick nasal mucus", "yellow nasal discharge",
            "green nasal discharge", "clear nasal discharge",
            "postnasal drip", "mucus dripping down the throat",
            "bad smell coming from the nose", "reduced sense of smell",
            "complete loss of smell", "sneezing after waking up",
            "sneezing around dust", "sneezing around perfume",
            "sneezing in cold weather", "nose pain", "nose swelling",
            "sore nasal passages", "dry throat", "scratchy throat",
            "itchy throat", "lump sensation in the throat",
            "feeling something stuck in the throat", "throat tightness",
            "throat swelling", "white spots on the tonsils",
            "swollen tonsils", "red tonsils",
            "throat irritation after talking", "painful voice production",
            "weak voice", "voice cracking", "pain when speaking",
            "difficulty producing saliva", "frequent swallowing",
            "excessive throat mucus", "bad taste in the throat",
            "throat burning after eating", "throat pain on one side",
            "throat pain in the morning", "throat pain at night",
            "neck gland swelling"
        ],
        "condition": "Catarrh / Ear, Nose & Throat Irritation",
        "otc_drugs": [
            "Cetirizine (10mg) or Loratadine (10mg) for allergy/catarrh",
            "Saline nasal spray or short-term decongestant spray (max 3-5 days)",
            "Throat lozenges or warm salt-water gargle; Paracetamol/Ibuprofen for throat/ear pain"
        ],
        "advice": "Stay well-hydrated, use warm steam inhalation for nasal/sinus congestion, rest your voice if hoarse, and never insert cotton swabs or sharp objects deep into the ear canal."
    },
    "respiratory": {
        "keywords": [
            "cough", "coughing", "dry cough", "wet cough", "persistent cough",
            "night cough", "coughing up mucus", "chest congestion", "wheezing",
            "rapid breathing", "noisy breathing", "chest tightness",
            "pain when breathing", "excessive mucus production",
            "frequent throat clearing", "breathlessness during exercise",
            "choking sensation", "excessive phlegm", "sneezing with coughing",
            "cough with chest pain", "cough after eating", "cough when lying down",
            "cough after waking up", "cough triggered by cold air",
            "cough triggered by dust", "cough triggered by perfume",
            "cough with wheezing", "cough with fever", "cough with night sweats",
            "cough with weight loss", "cough lasting several weeks",
            "cough with a barking sound", "cough with a whistling sound",
            "cough causing vomiting", "cough causing choking",
            "cough with throat pain", "cough with nasal congestion",
            "cough with chest mucus", "cough with breathing difficulty",
            "breathing faster than usual", "breathing slower than usual",
            "feeling unable to take a deep breath",
            "feeling of not getting enough air",
            "breathlessness while lying flat", "breathlessness while talking",
            "breathlessness while climbing stairs",
            "breathlessness during mild activity",
            "noisy breathing during sleep", "whistling when breathing out",
            "whistling when breathing in", "chest rattling sensation",
            "chest vibration when coughing", "chest discomfort when coughing",
            "chest pain when taking a deep breath", "chest pain when coughing",
            "chest pain after exercise", "chest pressure after physical activity",
            "chest burning sensation", "feeling of tightness in the chest",
            "frequent yawning to get air", "excessive mucus in the chest",
            "difficulty clearing chest mucus", "thick phlegm in the morning",
            "brown-coloured phlegm", "rust-coloured phlegm",
            "frothy sputum", "foul-smelling sputum", "repeated throat clearing"
        ],
        "condition": "Cough / Mild Respiratory or Chest Congestion",
        "otc_drugs": [
            "Dextromethorphan (for dry cough) or Guaifenesin / Bromhexine (for chesty mucus)",
            "Soothing honey/herbal cough syrup or lozenges",
            "Warm fluids and steam inhalation"
        ],
        "advice": "Drink warm liquids, avoid smoke, dust, and cold air triggers, and rest. Seek immediate medical care if you experience severe breathlessness, chest pain, or wheezing at rest."
    },
    "stomach_digestive": {
        "keywords": [
            "stomach pain", "stomachache", "stomach ache", "belly pain",
            "tummy ache", "acidity", "indigestion", "heartburn", "gastric",
            "stomach cramps", "abdominal pain", "lower abdominal pain",
            "upper abdominal pain", "bloating", "excessive gas", "acid reflux",
            "nausea", "vomiting", "frequent vomiting", "diarrhea", "diarrhoea",
            "loose stool", "stomach upset", "running stomach",
            "loss of appetite", "excessive burping",
            "stomach discomfort after eating", "stomach discomfort before eating",
            "pain around the belly button", "pain on the right side of the abdomen",
            "pain on the left side of the abdomen", "pain below the ribs",
            "pain above the belly button", "pain after drinking water",
            "pain after drinking milk", "pain after eating spicy food",
            "pain after eating oily food", "pain after eating fatty meals",
            "pain after eating large meals", "pain when pressing the stomach",
            "stomach tenderness", "stomach swelling", "hard swollen stomach",
            "abdominal tightness", "abdominal fullness", "abdominal heaviness",
            "stomach burning", "stomach rumbling after meals",
            "stomach rumbling without eating", "feeling full quickly",
            "feeling hungry shortly after eating", "excessive hunger",
            "reduced appetite in the morning", "feeling sick after eating",
            "feeling sick after drinking", "vomiting after meals",
            "vomiting yellow fluid", "vomiting green fluid",
            "vomiting undigested food", "vomiting after drinking water",
            "dry heaving", "repeated retching", "feeling nauseated in the morning",
            "nausea after travelling", "nausea after eating fatty food",
            "nausea with dizziness", "feeling unable to pass gas",
            "difficulty passing gas", "painful gas buildup",
            "gas trapped in the stomach", "abdominal swelling after meals",
            "stomach cramps before bowel movement",
            "stomach cramps after bowel movement", "diarrhoea after eating",
            "diarrhoea after drinking milk", "diarrhoea with abdominal cramps",
            "diarrhoea with fever", "diarrhoea with mucus",
            "repeated loose bowel movements",
            "alternating diarrhoea and constipation",
            "feeling of fullness after eating", "early satiety"
        ],
        "condition": "Stomach Upset / Indigestion, Reflux or Diarrhoea",
        "otc_drugs": [
            "Antacid tablets/suspension or Omeprazole (for heartburn/acidity/reflux)",
            "Simethicone (for gas/bloating) or Hyoscine (for mild cramps)",
            "Oral Rehydration Salts (ORS) & Zinc (for loose stool/diarrhoea)"
        ],
        "advice": "Sip ORS or water steadily if you have loose stool or vomiting, eat bland foods (rice, bananas, toast), and avoid spicy, fatty, or acidic meals. Get prompt medical care for high fever, persistent vomiting, or severe localized abdominal pain."
    },
    "bowel_rectal": {
        "keywords": [
            "mucus in stool", "pain during bowel movement",
            "frequent bowel movements", "foul-smelling stool", "watery stool",
            "pale stool", "greasy stool", "abdominal rumbling",
            "excessive flatulence", "stool with an unusual colour",
            "thin stool", "frequent urgent bowel movements",
            "sticky stool", "foamy stool", "very dark brown stool",
            "clay-coloured stool", "yellowish stool", "green stool",
            "orange stool", "undigested food in stool",
            "excessive mucus after bowel movement"
        ],
        "condition": "Bowel Habit or Stool Changes",
        "otc_drugs": [
            "Oral Rehydration Salts (ORS) if stools are watery or frequent",
            "Simethicone (for excess gas/flatulence)",
            "Fiber/hydration support if stools are irregular"
        ],
        "advice": "Stay hydrated and note any foods or medications that precede changes. Seek medical evaluation for persistent stool changes, pale/clay stools, fever, or any blood in stool."
    },
    "general_body": {
        "keywords": [
            "fever", "high temperature", "feeling hot", "chills", "body ache",
            "high body temperature", "low-grade fever", "shivering",
            "night sweats", "excessive sweating", "body aches",
            "general weakness", "fatigue", "tiredness", "exhaustion",
            "malaise", "loss of energy", "dehydration", "excessive thirst",
            "unexplained weight loss", "unexplained weight gain",
            "fever with sweating", "fever lasting several days",
            "fever after eating", "fever with skin rash",
            "fever with abdominal pain", "fever with vomiting",
            "fever with diarrhoea", "fever with sore throat",
            "fever with cough", "fever with loss of appetite",
            "feeling cold despite warm weather",
            "feeling hot without a measured fever",
            "repeated episodes of shivering", "sweating excessively at night",
            "sweating excessively during the day",
            "sweating without physical activity", "sweating while sleeping",
            "cold sweats", "unexpected episodes of sweating",
            "weakness after eating", "weakness after standing",
            "weakness after walking", "weakness after exercise",
            "feeling tired immediately after waking",
            "feeling tired throughout the day",
            "feeling exhausted after minor activity",
            "unusual physical tiredness", "feeling physically drained",
            "feeling weak after illness", "general body heaviness",
            "body aches after waking", "body aches after exercise"
        ],
        "condition": "Fever / Fatigue or General Body Symptoms",
        "otc_drugs": [
            "Paracetamol (500mg - 1000mg for fever and body aches)",
            "Oral Rehydration Salts (ORS) or electrolyte fluids (for dehydration/sweating)"
        ],
        "advice": "Rest, drink plenty of fluids, wear light breathable clothing, and monitor your temperature. Seek medical care if fever persists, spikes high, or comes with severe symptoms."
    },
    "skin_hair": {
        "keywords": [
            "allergy", "allergic", "rash", "itching", "itchy skin",
            "sneezing fits", "hives", "skin rash", "dry skin",
            "peeling skin", "red skin", "skin irritation", "skin redness",
            "skin blisters", "skin swelling", "skin bumps", "acne",
            "pimples", "boils", "skin ulcers", "skin discoloration",
            "dark patches on skin", "excessive hair loss", "dandruff",
            "scalp itching", "skin itching after bathing",
            "skin itching at night", "skin itching after sweating",
            "skin itching after eating", "skin burning sensation",
            "skin stinging sensation", "skin sensitivity to touch",
            "skin peeling after sun exposure", "skin dryness after bathing",
            "cracked skin on hands", "cracked skin on feet", "cracked heels",
            "red patches on the skin", "white patches on the skin",
            "brown patches on the skin", "small itchy skin bumps",
            "fluid-filled skin bumps", "painful skin lumps",
            "recurring skin boils", "pus-filled skin lesions",
            "skin rash after eating certain foods", "rash after using soap",
            "rash after using cosmetics", "rash after wearing jewellery",
            "rash after insect bites", "rash after sun exposure",
            "rash with fever", "rash with itching", "rash with skin pain",
            "rash spreading across the body", "swelling after insect bites",
            "swelling after taking medication", "swelling around the lips",
            "swelling around the face", "skin redness after scratching",
            "skin irritation after shaving", "skin irritation after sweating",
            "skin irritation in skin folds", "small red spots on the skin",
            "purple spots on the skin", "skin bruises without injury",
            "skin wounds that heal slowly", "skin cuts that keep reopening",
            "skin infections that keep recurring", "excessive scalp sweating",
            "scalp pain", "tender scalp", "scalp flakes", "scalp sores",
            "scalp redness", "patchy hair loss", "thinning hair",
            "hair breaking easily", "excessive facial hair growth",
            "ingrown hairs", "beard area itching", "beard area bumps",
            "scalp itching after shampooing", "scalp itching after hair treatment",
            "unusual nail discolouration", "brittle fingernails",
            "brittle toenails", "thickened toenails", "nail separation",
            "nail pain", "swelling around the nail", "ingrown toenail pain",
            "nail colour changes", "nail ridges", "nail breakage"
        ],
        "condition": "Skin, Scalp, Nail or Allergic Irritation",
        "otc_drugs": [
            "Cetirizine (10mg) or Loratadine (10mg) for itching/hives/allergies",
            "Calamine lotion, moisturizers, or mild hydrocortisone cream (for localized itch/rash)",
            "Benzoyl peroxide/salicylic acid wash (for mild acne) or anti-dandruff shampoo"
        ],
        "advice": "Avoid scratching and stop using any new soap, lotion, or food trigger that may have caused the reaction. Get urgent medical help if swelling involves the lips, tongue, or face or causes breathing trouble."
    },
    "muscle_bone_joint": {
        "keywords": [
            "backache", "back ache", "back pain", "lower back pain",
            "upper back pain", "neck pain", "shoulder pain", "knee pain",
            "elbow pain", "wrist pain", "ankle pain", "hip pain",
            "muscle pain", "muscle cramps", "muscle stiffness",
            "joint pain", "joint swelling", "joint stiffness",
            "muscle weakness", "leg pain", "arm pain", "foot pain",
            "heel pain", "difficulty walking", "unexplained muscle soreness",
            "cramping in the calf muscles", "thigh muscle cramps",
            "foot muscle cramps", "hand muscle cramps",
            "abdominal muscle cramps", "back muscle spasms",
            "neck muscle spasms", "shoulder muscle spasms",
            "facial muscle spasms", "stiff muscles after waking",
            "muscle pain when touched", "muscle pain without exercise",
            "muscle pain after exercise", "muscle pain at night",
            "muscle weakness in the morning", "leg weakness after walking",
            "arm weakness after lifting", "difficulty climbing stairs",
            "difficulty standing from a chair", "difficulty lifting heavy objects",
            "swollen fingers", "swollen toes", "swollen joints in the morning",
            "painful finger joints", "painful toe joints",
            "joint pain in cold weather", "joint pain after resting",
            "joint pain after exercise", "joint stiffness after sleeping",
            "cracking joints with pain", "cracking knees", "knee stiffness",
            "knee swelling after walking", "knee pain when bending",
            "knee pain when climbing stairs", "knee pain when kneeling",
            "shoulder stiffness", "shoulder pain when lifting the arm",
            "shoulder pain during sleep", "shoulder pain when reaching overhead",
            "neck stiffness after sleeping", "neck pain when turning the head",
            "neck pain when looking down", "neck pain spreading to the arm",
            "lower back stiffness", "back pain when bending",
            "back pain when standing", "back pain when sitting",
            "back pain when sleeping", "back pain spreading to the legs",
            "shooting pain down the leg", "sciatic-type leg pain",
            "heel pain in the morning", "heel pain when walking",
            "foot pain after standing", "pain under the foot",
            "pain in the sole of the foot", "swollen feet after standing",
            "foot numbness", "foot tingling"
        ],
        "condition": "Backache / Muscle, Joint or Bone Strain",
        "otc_drugs": [
            "Ibuprofen (200mg - 400mg with food) or Paracetamol (500mg - 1000mg)",
            "Topical pain-relief gel or warming/cooling rub (applied gently over intact skin)"
        ],
        "advice": "Rest the strained area, avoid heavy lifting or sudden twisting, and use warm compresses for stiffness or cold packs for fresh swelling. Seek medical care for severe joint swelling, inability to bear weight, or numbness/weakness down a limb."
    },
    "heart_circulation": {
        "keywords": [
            "chest discomfort", "heart palpitations", "racing heartbeat",
            "slow heartbeat", "irregular heartbeat", "swollen feet",
            "swollen ankles", "swollen legs", "cold hands", "cold feet",
            "poor circulation", "leg cramps while walking",
            "faintness when standing", "pale skin", "sudden loss of balance",
            "unexplained bruising", "chest pain when taking a deep breath",
            "chest pain after exercise", "chest pressure after physical activity",
            "chest burning sensation", "feeling of tightness in the chest"
        ],
        "condition": "Circulation, Swelling or Heartbeat Awareness",
        "otc_drugs": [
            "Avoid self-prescribing cardiac or blood-pressure drugs; consult a doctor or pharmacist first",
            "Supportive elevation of swollen legs/ankles when resting (if no chest/breathing distress)"
        ],
        "advice": "Sit or lie down safely if dizzy or lightheaded. Seek urgent emergency medical evaluation for any chest pain/pressure, fainting, palpitations with dizziness, or sudden swelling."
    },
    "urinary": {
        "keywords": [
            "painful urination", "burning when urinating", "frequent urination",
            "urgent need to urinate", "difficulty urinating", "cloudy urine",
            "dark urine", "foul-smelling urine", "reduced urine output",
            "excessive urination", "urinary incontinence", "bedwetting",
            "urine leakage", "lower abdominal discomfort when urinating",
            "bladder pain", "kidney area pain", "weak urine stream",
            "dribbling urine", "feeling of incomplete bladder emptying",
            "burning sensation when urinating", "pain at the end of urination",
            "pain at the beginning of urination", "pain throughout urination",
            "urinating more often at night", "waking up repeatedly to urinate",
            "passing small amounts of urine frequently",
            "sudden urge to urinate",
            "accidental urine leakage when coughing",
            "accidental urine leakage when sneezing",
            "accidental urine leakage when laughing",
            "accidental urine leakage during exercise",
            "feeling pressure in the bladder",
            "lower back pain with urinary symptoms",
            "side pain with urinary symptoms", "flank pain",
            "pain below the waist when urinating",
            "cloudy urine with unusual smell", "foamy urine",
            "red or pink urine", "very dark yellow urine",
            "reduced urine frequency", "excessive urine volume",
            "weak urine flow", "interrupted urine flow",
            "difficulty starting urination", "straining to urinate",
            "urine leakage during sleep", "painful bladder fullness"
        ],
        "condition": "Urinary Tract / Bladder or Hydration Symptoms",
        "otc_drugs": [
            "Drink plenty of water (unless advised to restrict fluids)",
            "Paracetamol (500mg - 1000mg) for mild discomfort while arranging medical care"
        ],
        "advice": "Do not hold urine for long periods and drink water steadily. See a doctor or clinic promptly for burning/painful urination, flank/kidney pain, fever, or blood/reddish color in urine."
    },
    "male_reproductive": {
        "keywords": [
            "testicular pain", "testicular swelling", "scrotal pain",
            "scrotal itching", "penile pain", "penile discharge",
            "penile swelling", "genital itching", "genital sores",
            "pain during ejaculation", "blood in semen",
            "erectile difficulties", "reduced sexual desire", "groin pain",
            "groin swelling", "painful erection", "penile rash",
            "testicular lump", "premature ejaculation",
            "difficulty maintaining an erection",
            "genital burning sensation", "genital skin irritation",
            "genital redness", "genital swelling",
            "genital sores with pain", "genital sores without pain",
            "unusual genital discharge", "genital rash after shaving",
            "painful lump in the groin", "swollen lymph nodes in the groin"
        ],
        "condition": "Male Genital / Groin or Sexual Health Symptoms",
        "otc_drugs": [
            "Avoid self-medicating unexplained sores, discharge, or swelling before clinical assessment",
            "Gentle unscented washing and loose breathable cotton underwear"
        ],
        "advice": "Seek prompt medical evaluation—especially for sudden or severe testicular/scrotal pain, swelling, lumps, discharge, or sores—so a clinician can diagnose and treat the exact cause safely."
    },
    "female_reproductive": {
        "keywords": [
            "menstrual cramps", "painful periods", "heavy menstrual bleeding",
            "irregular periods", "missed period", "spotting between periods",
            "vaginal itching", "vaginal discharge", "unusual vaginal odour",
            "vaginal dryness", "pelvic pain", "breast pain",
            "breast tenderness", "breast swelling", "nipple discharge",
            "pain during intercourse", "painful urination during pregnancy",
            "morning sickness", "hot flashes", "menstrual bloating",
            "pain in the lower pelvis", "pelvic pressure", "pelvic heaviness",
            "abdominal pain during menstruation", "severe menstrual cramps",
            "menstrual pain spreading to the back",
            "menstrual pain spreading to the thighs",
            "menstrual bleeding lasting longer than usual",
            "menstrual bleeding with large clots",
            "unexpected bleeding between periods"
        ],
        "condition": "Menstrual, Pelvic, Breast or Pregnancy-Related Symptoms",
        "otc_drugs": [
            "Ibuprofen or Paracetamol (only if safe in your health/pregnancy status; confirm with pharmacist/doctor)",
            "Warm compress on lower abdomen/pelvis for cramps",
            "Ginger or small bland frequent meals for mild morning sickness"
        ],
        "advice": "If you could be pregnant, always check with a doctor or pharmacist before taking any medication. Seek medical care for severe pelvic pain, heavy bleeding, unusual discharge, or breast lumps/nipple changes."
    },
    "sleep_mood": {
        "keywords": [
            "insomnia", "difficulty falling asleep",
            "waking up frequently at night", "excessive daytime sleepiness",
            "snoring", "restless sleep", "nightmares", "restlessness",
            "irritability", "anxiety", "excessive worrying", "low mood",
            "feeling sad", "loss of interest", "panic attacks",
            "difficulty relaxing", "emotional exhaustion",
            "sudden mood changes", "difficulty staying awake"
        ],
        "condition": "Sleep, Stress, Mood or Mental Wellness Symptoms",
        "otc_drugs": [
            "Non-drug sleep hygiene and relaxation routines first",
            "Consult a pharmacist or healthcare provider before using any sleep or calming aid"
        ],
        "advice": "Keep a consistent sleep schedule, limit caffeine and screens before bed, and take slow deep breaths during stress. Reach out to a healthcare professional or trusted support if low mood, anxiety, or sleep issues persist."
    },
    "mouth_dental": {
        "keywords": [
            "toothache", "tooth ache", "tooth pain", "tooth sensitivity",
            "bleeding gums", "swollen gums", "mouth ulcers", "bad breath",
            "dry mouth", "excessive saliva", "tongue pain", "swollen tongue",
            "white patches in mouth", "difficulty opening mouth", "jaw pain",
            "mouth bleeding", "lip swelling", "cracked lips",
            "difficulty chewing", "burning sensation in mouth",
            "loss of taste", "persistent hiccups"
        ],
        "condition": "Mouth, Gum, Tooth or Jaw Symptoms",
        "otc_drugs": [
            "Paracetamol or Ibuprofen (with food) for temporary tooth/jaw pain",
            "Warm salt-water rinses or soothing oral gel/lip balm"
        ],
        "advice": "Rinse gently with warm salt water, keep teeth and gums clean with a soft brush, and avoid very hot, cold, or sugary foods. See a dentist for toothaches or gum swelling, and get urgent help for lip/tongue swelling."
    }
}

MANDATORY_DISCLAIMER = (
    "\n\n🩺 *A friendly note from your chemist:* I'm here to give you quick, general over-the-counter guidance, "
    "but I'm an AI assistant—not a replacement for a real doctor. If your symptoms persist or worsen, "
    "please visit a licensed pharmacist or healthcare provider in person!"
)

# --- GROQ NATURAL LANGUAGE PROCESSING ---
def analyze_with_groq(user_text: str) -> str | None:
    """Use Groq API for natural language understanding when keyword matching has no direct hit."""
    if not GROQ_API_KEY:
        return None

    system_prompt = (
        "You are a warm, careful virtual neighborhood pharmacy assistant. "
        "The user is describing symptoms in natural language. "
        "1. Do NOT diagnose definitively. "
        "2. Suggest safe, common over-the-counter (OTC) options with brief practical caveats (e.g., taking NSAIDs with food, confirming malaria RDT, not doubling paracetamol). "
        "3. Give concise, practical home-care advice. "
        "4. Keep formatting clean and readable on both phone and desktop using Telegram Markdown (*bold*, bullet points). "
        "5. Do not include the final disclaimer yourself because the caller appends MANDATORY_DISCLAIMER."
    )

    payload = {
        "model": GROQ_MODEL,
        "temperature": 0.4,
        "max_tokens": 550,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }

    req = urlrequest.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "TelegramPharmacyBot/1.0",
        },
        method="POST",
    )

    try:
        with urlrequest.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"].strip()
            if content:
                return (
                    "Hey there! I hear you, let's see how we can get you feeling better.\n\n"
                    + content
                    + MANDATORY_DISCLAIMER
                )
    except (HTTPError, URLError, KeyError, IndexError, TimeoutError, json.JSONDecodeError) as exc:
        logging.warning("Groq API fallback triggered: %s", exc)

    return None

# --- BOT HANDLERS ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = update.effective_user.first_name
    await update.message.reply_text(
        f"Hi {user_name}! 👋 I'm your virtual neighborhood pharmacist.\n\n"
        "Tell me what's bothering you today—whether you have a headache, stomach pain, "
        "a cold, or anything else—and I'll help recommend safe over-the-counter options! 💊"
    )

async def handle_symptoms(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_text = update.message.text.lower()
    
    for flag in RED_FLAGS:
        if flag in user_text:
            emergency_msg = (
                f"🚨 *PLEASE READ THIS CAREFULLY* 🚨\n\n"
                f"You mentioned experiencing *'{flag}'*. Because this can point to a serious medical emergency, "
                "please **do not** self-medicate. Head directly to the nearest hospital emergency room right away!"
            )
            log_interaction(user.id, user.username or user.first_name, user_text, emergency_msg)
            await update.message.reply_markdown(emergency_msg)
            return

    matched_conditions = []
    for key, data in SYMPTOM_DB.items():
        for keyword in data["keywords"]:
            if keyword in user_text:
                if data not in matched_conditions:
                    matched_conditions.append(data)
                break

    if matched_conditions:
        response_text = "Hey there! I hear you, let's see how we can get you feeling better. Based on what you described:\n\n"
        for item in matched_conditions:
            response_text += f"💡 *What it sounds like:* {item['condition']}\n"
            response_text += f"💊 *Safe Chemist Options:* {', '.join(item['otc_drugs'])}\n"
            response_text += f"🌱 *What you can do at home:* {item['advice']}\n\n"
        response_text += "Take it easy and take care of yourself!" + MANDATORY_DISCLAIMER
    else:
        groq_reply = analyze_with_groq(update.message.text)
        if groq_reply:
            response_text = groq_reply
        else:
            response_text = (
                "I'm so sorry you're not feeling well! Could you tell me a bit more specifically? "
                "For example, are you dealing with a **headache**, **stomach pain**, **fever**, **cold**, **cough**, or **diarrhea**?"
            )

    log_interaction(user.id, user.username or user.first_name, user_text, response_text)
    await update.message.reply_markdown(response_text)
    log_interaction(user.id, user.username or user.first_name, user_text, response_text)
    await update.message.reply_markdown(response_text)

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logging.error("Exception while handling an update:", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "Sorry, something went wrong while processing your message. Please try again in a moment."
            )
        except Exception:
            pass

# --- TINY HTTP SERVER FOR RENDER WEB SERVICE HEALTH CHECKS ---

# --- TINY HTTP SERVER FOR RENDER WEB SERVICE HEALTH CHECKS ---
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Pharmacy Bot Web Service is active!")
        
    def log_message(self, format, *args):
        return  # Suppress default server logs to keep console clean

def run_web_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    print(f"Health check web server listening on port {port}...")
    server.serve_forever()

if __name__ == "__main__":
    init_db()

    # Start the web server in a background thread so Render's health checks pass
    web_thread = threading.Thread(target=run_web_server, daemon=True)
    web_thread.start()

    # Configure timeout and start bot polling
    custom_request = HTTPXRequest(
        connection_pool_size=8,
        read_timeout=30.0,
        write_timeout=30.0,
        connect_timeout=30.0,
    )

    app = ApplicationBuilder().token(TELEGRAM_TOKEN).request(custom_request).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_symptoms))
    app.add_error_handler(error_handler)
    print("Human-like Pharmacy Bot is running via polling with health server...")
    app.run_polling(drop_pending_updates=True)