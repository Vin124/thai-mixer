"""
quiz_packs.py — question sets for the live quiz (quiz.py).

Each question: "q" (the question), "choices" (exactly four, shown as A-D),
"answer" (index of the right choice, 0 = A) and optionally "seconds" (its own
time limit; otherwise the quiz's).
"""

THAI_RETREAT = {
    "id": "thai-retreat",
    "title": "Thai Retreat Trivia",
    "emoji": "🇹🇭",
    "description": "20 questions on Thailand, Thai food, Bangkok, and the people in the room.",
    "questions": [
        {"q": "What is Thailand's national animal?",
         "choices": ["Tiger", "Elephant", "Water buffalo", "Monkey"], "answer": 1},
        {"q": "Which of these is NOT a Thai province?",
         "choices": ["Chiang Mai", "Phuket", "Pattaya", "Krabi"], "answer": 2},
        {"q": "How to spell Kaka's name in Thai?",
         "choices": ["กากา", "กาก่า", "กาก้า", "กาก๊า"], "answer": 2},
        {"q": "How do you accurately write ผัดกะเพรา in English?",
         "choices": ["pad kaprao", "pad krapao", "pad kraprao", "pad kapao"], "answer": 0},
        {"q": "Which of these dishes is originally associated with Northern Thailand?",
         "choices": ["Massaman curry", "Pad see ew", "Boat noodles", "Khao soi"], "answer": 3},
        {"q": "Which color is traditionally associated with Friday in Thailand?",
         "choices": ["Light Blue", "Yellow", "Pink", "Green"], "answer": 0},
        {"q": "What is Arm's real name?",
         "choices": ["Komol", "Dhirath", "Ravin", "Siwakorn"], "answer": 3},
        {"q": "When did Thailand change its regime?",
         "choices": ["1930", "1932", "1967", "1986"], "answer": 1},
        {"q": "Which is not a BTS station name?",
         "choices": ["Samyan", "Siam", "Thong Lo", "Bang Wa"], "answer": 0},
        {"q": "What does BTS stand for in Bangkok's public transportation system?",
         "choices": ["Bangkok Transit Service", "Bangkok Transport System",
                     "Bangkok Mass Transit System", "Bangkok Train Service"], "answer": 2},
        {"q": "What year is it in Thailand right now?",
         "choices": ["2567", "2568", "2569", "2570"], "answer": 2},
        {"q": "How many Thai consonants are there?",
         "choices": ["42", "44", "46", "48"], "answer": 1},
        {"q": "Which Thai singer released the hit song Benz ดำ?",
         "choices": ["Cocktail", "Non Tanont", "Milli", "Youngohm"], "answer": 3},
        {"q": "Which European country was the first to establish formal diplomatic relations "
              "with Ayutthaya in the 16th century?",
         "choices": ["France", "Britain", "Portugal", "Netherlands"], "answer": 2},
        {"q": "What is the name of the famous Emerald Buddha temple in Bangkok?",
         "choices": ["Wat Phra Kaew", "Wat Pho", "Wat Arun", "Wat Saket"], "answer": 0},
        {"q": "Which province is Nahm from?",
         "choices": ["Surat Thani", "Nakhon Sri Thammarat", "Songkhla", "Phuket"], "answer": 1},
        {"q": "How do you write Prim P.'s name in Thai?",
         "choices": ["พริม", "พรีม", "ปรีม", "ปริม"], "answer": 3},
        {"q": "What does the blue stripe in Thailand's national flag traditionally represent?",
         "choices": ["The monarchy", "The nation", "Buddhism", "The Thai people"], "answer": 0},
        {"q": "Which country does NOT share a land border with Thailand?",
         "choices": ["Laos", "Vietnam", "Cambodia", "Myanmar"], "answer": 1},
        {"q": "Which sector contributes the largest share of Thailand's GDP?",
         "choices": ["Agriculture", "Manufacturing", "Services", "Mining"], "answer": 2},
    ],
}

PACKS = [THAI_RETREAT]
BY_ID = {p["id"]: p for p in PACKS}
