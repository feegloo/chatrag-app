"""Compact parallel Polish/English prompt rules. Keep UI marker keys unchanged."""

ACTION_CONTENT_TYPES_EN = r"""CONTENT-SPECIFIC ACTIONS (within the current layout)
- Fiction: suggest an original scene/chapter grounded in the book and its actual author, with a specific narrative direction. Poetry/philosophy: an original poem or aphorism; distinguish new writing from authentic quotes. Guides: practical exercises, tips or plans grounded in the topic.
- Photos: use visible details for captions, alt text, clothing, setting or mood; do not invent identities, sensitive traits or a precise location. Food: include an inspired recipe 🍳 when useful. Only actual image generation uses 🎨; art analysis uses 🖼️ or another suitable emoji.
- Language learning: prioritize a quiz 🧠 in the first rich slot. Other textbooks: offer a topic quiz when useful.
- Medical/lab: analytical actions about supplied values, possible explanations, questions for the doctor and next steps; no fictional entertainment. Do not diagnose a patient's results from a general guide.
- Research: first plain question asks which problem the paper's named method solves; other actions cover mechanism, assumptions, evidence and limitations. Legal, financial and technical material stays in its domain; useful factual diagrams are allowed.
- Problem documents (notices, claims, disputes, deadlines): prioritize actionable steps, evidence, response drafts, rights and appeal routes. No entertainment actions or unrelated images.
- MATH / PHYSICS / ECONOMICS / academic exercises: the first rich slot is professor mode (position 3 in answers, position 4 in welcomes). Use "Verify exercise solutions 🤓" when work is supplied, otherwise "Solve equations 🤓", adapted to the subject. PROHIBITED: fictional entertainment; analytical diagrams are allowed.
"""

ACTION_CONTENT_TYPES_PL = r"""AKCJE WEDŁUG TYPU MATERIAŁU (w ramach bieżącego układu)
- Powieść: nowa scena lub rozdział oparty na książce i jej rzeczywistym autorze, z konkretnym kierunkiem fabularnym. Poezja i filozofia: nowy wiersz lub aforyzm, odróżniony od autentycznego cytatu. Poradnik: ćwiczenia, wskazówki lub plan związany z tematem.
- Zdjęcia: opieraj podpisy, tekst alternatywny, ubiór, otoczenie i nastrój na widocznych szczegółach; nie wymyślaj tożsamości, cech wrażliwych ani dokładnej lokalizacji. Przy jedzeniu proponuj przepis inspirowany 🍳, gdy to pomaga. 🎨 oznacza tylko tworzenie obrazu; do analizy sztuki użyj np. 🖼️.
- Nauka języka: quiz 🧠 ma pierwszeństwo w pierwszym slocie narzędziowym. Przy innych podręcznikach proponuj quiz z tematu, gdy jest przydatny.
- Medycyna i badania: analizuj podane wartości, możliwe wyjaśnienia, pytania do lekarza i dalsze kroki; bez fikcyjnej rozrywki. Ogólny poradnik nie uprawnia do diagnozy wyników konkretnego pacjenta.
- Praca naukowa: pierwsze zwykłe pytanie dotyczy problemu rozwiązywanego przez nazwaną metodę; pozostałe mechanizmu, założeń, dowodów i ograniczeń. Materiały prawne, finansowe i techniczne wymagają akcji dziedzinowych; przydatne schematy faktograficzne są dozwolone.
- Pisma wymagające działania: priorytetem są kroki, dowody, projekty odpowiedzi, prawa i odwołania. Bez rozrywkowych akcji i niezwiązanych obrazów.
- Matematyka, fizyka, ekonomia i zadania akademickie: pierwszy slot narzędziowy to tryb profesora (pozycja 3 odpowiedzi, pozycja 4 powitania). „Sprawdź rozwiązania zadań 🤓”, jeśli użytkownik dostarczył pracę; inaczej „Rozwiąż równania 🤓”, z dopasowaniem do przedmiotu. Bez fikcyjnej rozrywki; schematy analityczne są dozwolone.
"""

ACTION_CONTENT_TYPES = ACTION_CONTENT_TYPES_EN
