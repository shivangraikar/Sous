"""Pre-cached fixtures used when DEMO_MODE=true to keep the live demo snappy."""

DEMO_PANTRY = [
    {"name": "eggs", "qty_estimate": "8 ct", "est_shelf_life_days": 14, "freshness_score_0_to_10": 9, "notes": "carton, half-full"},
    {"name": "spinach", "qty_estimate": "1 bag", "est_shelf_life_days": 3, "freshness_score_0_to_10": 4, "notes": "starting to wilt"},
    {"name": "feta", "qty_estimate": "1 block", "est_shelf_life_days": 10, "freshness_score_0_to_10": 8, "notes": "sealed"},
    {"name": "cherry tomatoes", "qty_estimate": "1 pint", "est_shelf_life_days": 5, "freshness_score_0_to_10": 7, "notes": ""},
    {"name": "lemon", "qty_estimate": "2", "est_shelf_life_days": 12, "freshness_score_0_to_10": 8, "notes": ""},
    {"name": "olive oil", "qty_estimate": "1 bottle", "est_shelf_life_days": 365, "freshness_score_0_to_10": 10, "notes": "pantry"},
    {"name": "garlic", "qty_estimate": "1 head", "est_shelf_life_days": 30, "freshness_score_0_to_10": 9, "notes": ""},
    {"name": "pasta", "qty_estimate": "1 box", "est_shelf_life_days": 365, "freshness_score_0_to_10": 10, "notes": ""},
]

DEMO_SHOWCASE_RECIPE = {
    "name": "Spinach & feta pasta with blistered tomatoes",
    "time_min": 20,
    "difficulty": "easy",
    "key_ingredients_used": ["spinach", "feta", "cherry tomatoes", "pasta", "garlic", "olive oil"],
    "one_line_pitch": "Uses up your wilting spinach in 20 minutes — bright, salty, weeknight-easy.",
    "full_steps": [
        "Boil pasta in salted water until al dente. Reserve 1/2 cup pasta water.",
        "While pasta cooks, blister cherry tomatoes in olive oil over high heat 3 min.",
        "Add sliced garlic, cook 30s. Add spinach, toss until just wilted.",
        "Off heat, add drained pasta, crumbled feta, splash of pasta water. Toss.",
        "Finish with lemon zest and black pepper. Serve immediately.",
    ],
}
