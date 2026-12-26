# Knowledge handbooks

Two handbooks that the AI plan generator reads for guidance:

- `workout/` — the Workout Handbook
- `diet/` — the Diet Handbook

Each chapter is one Markdown file. The Markdown is the source: it is what gets split, embedded and stored in the vector database. The PDFs (`workout_handbook.pdf`, `diet_handbook.pdf`) are built from the same files so a coach can read and review them.

## 1. Review and approval

The handbooks were drafted by AI. **A chapter is used for real plans only after a coach has approved it.**

1. Build the PDFs: `python -m app.rag.build_pdf` (from `backend/`).
2. The coach reads a chapter and corrects the Markdown file if needed.
3. The coach approves it: `python -m app.rag.review approve --kb workout --chapter 12 --by "Coach name"`.
4. Approvals are recorded in `approvals.json` with the file's fingerprint. **Editing a chapter after approval cancels its approval**, so changed text is always reviewed again.
5. Ingestion (`python -m app.rag.ingest`) marks every chunk as approved or draft. With `KB_REQUIRE_APPROVED=true` (the default) the plan generator ignores draft chunks.

Check the state at any time with `python -m app.rag.review status`.

Each PDF must stay **under 250 pages**; the build fails if it doesn't.

## 2. File format

File name: `NN-short-title.md` (two-digit chapter number).

```markdown
---
kb: workout
chapter: 3
title: Programming for fat loss, bulking and maintenance
summary: One sentence saying what the chapter covers.
---

# Chapter 3: Programming for fat loss, bulking and maintenance

One short introduction paragraph.

## A section

Tags: goal=lose_fat, level=beginner

Text of the section.

### A subsection

Text of the subsection.
```

Rules:

- `kb` is `workout` or `diet`. `chapter`, `title` and `summary` are required.
- One `#` heading per file, then `##` sections and `###` subsections. No deeper headings.
- **Every `##` or `###` block must make sense on its own**, because each one is retrieved separately. Name the goal, body part, condition or food in the text instead of writing "as above".
- Keep each block between about 120 and 400 words.
- An optional `Tags:` line may follow a heading, on its own line, with `key=value` pairs separated by commas. Allowed keys and values are in section 4.
- Allowed Markdown: paragraphs, `-` bullet lists, `1.` numbered lists, simple tables, `**bold**`, `*italic*`. No images, links, HTML, code blocks, footnotes or nested lists.
- Use plain punctuation that any font can print: straight quotes, hyphens, "to" for ranges ("8 to 12 reps"), ">=" written as "at least", "x" for multiplication. No emoji, arrows or special symbols.
- Metric units (kg, g, cm, ml, kcal).

## 3. Writing rules

1. **Original wording.** Write from general, widely accepted coaching and nutrition practice (for example the WHO physical activity guidelines and the ICMR-NIN Dietary Guidelines for Indians). Do not copy text from any book, site or paper. Do not name brands or products.
2. **No invented evidence.** No made-up statistics, study names, percentages or citations. If a figure is not common knowledge, describe the idea in words instead.
3. **Conservative and safe.** When in doubt, recommend the gentler option. Pain is a reason to stop, not to push through.
4. **Not medical advice.** Never diagnose, never recommend or adjust medication or supplement doses for a condition, never promise a medical result. Say when a doctor, physiotherapist or dietitian must be involved.
5. **Match the app.** The numbers and names in section 4 are what the app enforces. The handbooks explain and support them; they must never contradict them.
6. **No nutrition numbers per food or dish.** Calories and macros come from the app's food catalog, not from the handbooks. Describe foods in words (a good protein source, mostly carbohydrate, high in fat).
7. **Plain English** for a coach and an interested customer. Short sentences. Explain a term the first time it is used.
8. **Practical.** Prefer what to do, how, how much, what to watch for, and what to change when it isn't working.

## 4. What the app enforces

### Customer profile values

| Field | Values |
|---|---|
| Goal | `lose_fat`, `lean_bulk`, `aggressive_bulk`, `maintain`, `recomp`, `general_fitness`, `endurance`, `strength` |
| Experience | `beginner`, `intermediate`, `advanced` |
| Training location | `gym` (barbells, machines, dumbbells), `home` (bodyweight and resistance bands) |
| Training days per week | 2, 3, 4, 5 or 6 |
| Activity level | `sedentary`, `light`, `moderate`, `active`, `very_active` |
| Stress level | `low`, `medium`, `high` |
| Injury body part | `knee`, `lower_back`, `upper_back`, `shoulder`, `elbow`, `wrist`, `hip`, `ankle`, `neck`, `other` |
| Injury severity | `mild`, `moderate`, `severe`, `chronic` |
| Injury status | `recovered`, `recovering`, `active_pain` (still painful) |
| Medical condition | `hypertension`, `diabetes`, `heart_condition`, `pcos`, `thyroid`, `asthma`, `pregnancy`, `other` |
| Diet type | `vegan`, `vegetarian` (no meat, fish or eggs), `eggetarian` (vegetarian plus eggs), `non_vegetarian` |
| Budget | `low`, `medium`, `high` |
| Allergen groups | `dairy`, `peanut`, `nuts`, `gluten`, `egg`, `soy`, `fish` |

`Tags:` keys: `goal`, `level`, `location`, `body_part`, `condition`, `diet`, `allergen`, `topic`. Values come from the table above; `topic` is free text of one or two words.

### Training rules

| Goal | Sets per exercise (intermediate) | Reps |
|---|---|---|
| `lose_fat` | 3 | 12 to 15 |
| `lean_bulk`, `aggressive_bulk` | 4 | 6 to 10 |
| `maintain`, `general_fitness` | 3 | 10 to 12 |
| `recomp` | 3 | 8 to 12 |
| `endurance` | 3 | 15 to 20 |
| `strength` | 4 | 3 to 5 |

- Beginners do one set fewer, advanced lifters one more. Sets always stay between 2 and 5.
- High stress removes one set from every exercise.
- **Injuries.** A recovered mild or moderate injury excludes nothing (start light). Any other injury excludes the exercises that load that body part. A severe or still-painful injury also removes one set and needs clearance from a doctor or physiotherapist.
- **Safe mode** applies whenever any medical condition is declared: no extra sets for advanced lifters and one set fewer, no heavy low-rep work (10 to 12 reps instead), and high-intensity exercises replaced by gentler ones.
- Training days are spread across the week with rest days between them where possible.

### Nutrition rules

- Daily calories come from the app's calculation (energy needs for the activity level, plus or minus the goal's change). The handbooks never set a calorie number for a person.
- Goal changes per day: `lose_fat` about 400 kcal below maintenance; `lean_bulk` about 250 above; `aggressive_bulk` about 500 above; `strength` about 150 above; the other goals at maintenance.
- Safe pace: at most about 1 kg lost or 0.5 kg gained per week.
- Calorie floor: never below 1500 kcal for men, 1200 for women.
- Safe mode (any medical condition): at most 300 kcal below or 250 above maintenance. **No deficit at all during pregnancy.**
- Protein per kg of body weight: `lose_fat` 2.2 g, `recomp` 2.4 g, `lean_bulk` and `aggressive_bulk` 2.0 g, `strength` 1.8 g, others 1.6 g.
- Fat is about a quarter of calories (a fifth for `endurance`), never below 0.8 g per kg. Carbohydrate fills the rest.
- Four eating occasions: Breakfast (about 25% of the day), Lunch (30%), Snack (15%), Dinner (30%).

### Exercises the app can use

Lower body and core: Back squat, Goblet squat, Bodyweight squat, Leg press, Lunges, Bulgarian split squat, Step-ups, Deadlift, Romanian deadlift, Single-leg RDL, Glute bridge, Calf raise, Kettlebell swings, Jump squats, Plank, Core circuit.

Upper body: Bench press, Dumbbell press, Incline dumbbell press, Push-ups, Decline push-ups, Pike push-ups, Overhead press, Lateral raise, Resistance band lateral raise, Triceps pushdown, Bench dips, Pull-ups, Lat pulldown, Resistance band pulldown, Inverted table rows, Barbell row, Dumbbell row, Backpack rows, Face pulls, Resistance band face pulls, Barbell curl, Hammer curl, Resistance band curl, Resistance band hammer curl.

Cardio, conditioning and mobility: Dumbbell thrusters, Burpees, Mountain climbers, Bike sprints, Rowing intervals, High-knee sprints, Hill sprints, 400m repeats, Tempo intervals, Steady run, Warm-up jog, Cool-down, Incline walk, Brisk walk, Cycling, Mobility work, Stretching.

Home versions of gym exercises: Bench press and Dumbbell press become Push-ups; Incline dumbbell press becomes Decline push-ups; Overhead press becomes Pike push-ups; Triceps pushdown becomes Bench dips; Lat pulldown becomes Resistance band pulldown; Pull-ups become Inverted table rows; Barbell row and Dumbbell row become Backpack rows; curls, lateral raises and face pulls become their resistance band versions; Back squat and Goblet squat become Bodyweight squat; Leg press becomes Bulgarian split squat; Romanian deadlift becomes Single-leg RDL; Deadlift becomes Glute bridge; Kettlebell swings become Jump squats; Dumbbell thrusters become Burpees; Bike sprints become High-knee sprints; Rowing intervals become Mountain climbers; Incline walk becomes Brisk walk.

Gentler versions used in safe mode: Kettlebell swings become Glute bridge; Dumbbell thrusters become Dumbbell press; Bike sprints become Cycling; Rowing intervals become Incline walk; Hill sprints, 400m repeats, Tempo intervals, High-knee sprints and Mountain climbers become Brisk walk; Jump squats and Burpees become Bodyweight squat.

Exercises removed for an injury:

| Body part | Removed |
|---|---|
| `knee` | Dumbbell thrusters, Back squat, Goblet squat, Bodyweight squat, Leg press, Lunges, Bulgarian split squat, Step-ups, Jump squats, Burpees, Hill sprints, High-knee sprints |
| `lower_back` | Deadlift, Dumbbell thrusters, Romanian deadlift, Barbell row, Back squat, Kettlebell swings, Single-leg RDL, Backpack rows |
| `upper_back` | The `lower_back` list plus Pull-ups, Inverted table rows |
| `shoulder` | Dumbbell thrusters, Overhead press, Pike push-ups, Bench press, Dumbbell press, Incline dumbbell press, Push-ups, Decline push-ups, Pull-ups, Lateral raise, Resistance band lateral raise, Bench dips, Burpees |
| `elbow` | Triceps pushdown, Bench dips, Barbell curl, Hammer curl, Resistance band curl, Resistance band hammer curl |
| `wrist` | Dumbbell thrusters, Push-ups, Decline push-ups, Pike push-ups, Burpees, Bench dips, Mountain climbers, Barbell curl |
| `hip` | Dumbbell thrusters, Back squat, Deadlift, Romanian deadlift, Single-leg RDL, Lunges, Bulgarian split squat, Step-ups, Kettlebell swings, Hill sprints |
| `ankle` | Jump squats, Burpees, Hill sprints, High-knee sprints, 400m repeats, Tempo intervals, Steady run, Warm-up jog, Lunges, Calf raise |
| `neck` | Overhead press, Pike push-ups, Back squat, Dumbbell thrusters |

### Foods the app can use

Grains and starches: Rolled oats (gluten), Brown rice (cooked), Quinoa (cooked), Whole-wheat bread (gluten), Whole-wheat pasta (cooked) (gluten), Sweet potato.

Fruit: Banana, Apple, Mixed berries.

Animal protein: Chicken breast, Salmon fillet (fish), Tuna (fish), Lean beef, Eggs (egg).

Dairy: Milk, Greek yoghurt, Cottage cheese, Paneer, Whey protein (all dairy).

Plant protein: Firm tofu (soy), Tempeh (soy), Edamame (soy), Soy milk (soy), Pea protein, Chickpeas (cooked), Red lentils (cooked), Black beans (cooked).

Fats: Almonds (nuts), Mixed nuts (nuts), Peanut butter (peanut), Olive oil, Avocado, Chia seeds.

Vegetables: Mixed vegetables, Broccoli, Spinach, Salad greens.

Meals the app already knows:

- Breakfast: Oats & berry bowl, Chia pudding, Tofu scramble, PB banana toast, Protein oats, Yoghurt parfait, Eggs on toast.
- Lunch: Chickpea quinoa salad, Tempeh stir-fry, Lentil & veg bowl, Tofu poke bowl, Paneer rice bowl, Egg salad bowl, Chicken & rice bowl, Tuna pasta.
- Snack: Nuts & fruit, PB toast, Edamame & banana, Plant protein shake, Yoghurt & almonds, Cottage cheese bowl.
- Dinner: Lentil dal & rice, Black bean bowl, Tofu curry, Chickpea curry, Salmon & sweet potato, Beef & roast veg.

## 5. Library entries

Library chapters hold one `###` entry per exercise or food, with the heading spelled **exactly** as in section 4.

Exercise entry:

```markdown
### Goblet squat

Tags: location=gym, level=beginner, topic=lower body

- **What it is:** one or two sentences.
- **Works:** main muscles.
- **Loads:** joints and areas under stress (use the app's body part names in words: knee, lower back, hip ...).
- **Equipment:** what is needed.
- **Setup:** how to get into position.
- **How to do it:** the movement, in two to four short sentences.
- **Coaching cues:** two or three short cues.
- **Common mistakes:** two or three, each with the fix.
- **Easier:** an easier version from the app's list.
- **Harder:** a harder version from the app's list.
- **Avoid or change when:** injuries and conditions for which it is removed or swapped, matching section 4.
```

Food entry:

```markdown
### Red lentils (cooked)

Tags: diet=vegan, topic=plant protein

- **What it is:** one or two sentences.
- **Mainly provides:** protein, carbohydrate, fat or fibre, in words.
- **Fits diets:** vegan, vegetarian, eggetarian, non-vegetarian.
- **Allergen group:** none, or the group from section 4.
- **Best used in:** which meals of the day and with which other catalog foods.
- **Indian kitchen:** how it is commonly cooked and eaten in India.
- **Swap for:** two or three other catalog foods that do the same job.
- **Budget:** low, medium or high cost, and a cheaper swap if it is high.
- **Watch for:** portion, preparation or tolerance points.
```
