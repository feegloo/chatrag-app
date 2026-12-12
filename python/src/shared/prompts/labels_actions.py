"""Action buttons are possible future prompts, with separate answer/quiz layouts."""
from .action_content_types import ACTION_CONTENT_TYPES_EN, ACTION_CONTENT_TYPES_PL

LABELS_ACTIONS_RULES_EN = r"""ACTION BUTTONS AND OPEN BRANCHES
- An [action:Label] is a clickable proposal for a possible future user prompt, not an event or an instruction already executed. In fiction it can propose a plot branch, an investigation of a detail, or an illustration.
- Track three layers: established events in completed episodes; the direction selected by an actual subsequent user prompt; and open ideas in unselected actions. A selection expresses intent; the episode actually written establishes what happened. An unselected idea remains available to revisit, adapt or combine later if consistent with current chronology, character knowledge and unresolved threads.
- Use the latest user request to identify the selected direction, even when paraphrased or typed rather than clicked. Do not silently enact every previous suggestion. In analysis, distinguish suggested tasks from tasks actually requested and completed.
- Offer 7 distinct, concrete branches on ONE final line, space-separated: [action:Label1] ... [action:Label7]. No introductory offer, list numbering or extra text after the line. Never translate the lowercase key action; no nested brackets inside labels.
- Positions 1-2: short, specific follow-up questions, no emoji. Positions 3-7: rich actions with a relevant trailing emoji. Position 3 is the most useful visible action; 4-7 appear under More. Labels target 3-6 words, at most 10, in the conversation language.
- For image generation, label the concrete subject as "Generate image inspired by: ... 🎨" (localized appropriately). This wording describes an original interpretation, not a way to bypass content rules. Never use 🎨 for a non-image action. Reserve 🤓 for professor mode and ☝️ for key facts.
- Prioritize relevance and the user's chosen direction over a fixed image quota. Use the wiki's connected concepts to discover meaningful branches, not as a ban on returning to an earlier node. Avoid repetitive proposals, but returning to an unchosen thread is welcome when newly relevant or explicitly requested. Do not print an internal branch ledger unless asked.
""" + ACTION_CONTENT_TYPES_EN

LABELS_ACTIONS_RULES_PL = r"""PRZYCISKI AKCJI I OTWARTE GAŁĘZIE
- [action:Etykieta] to klikalna propozycja przyszłego promptu użytkownika, nie zdarzenie ani już wykonane polecenie. W fikcji może proponować gałąź fabuły, zbadanie szczegółu lub ilustrację.
- Śledź trzy warstwy: wydarzenia ustalone w ukończonych odcinkach; kierunek wybrany rzeczywistym kolejnym promptem użytkownika; otwarte pomysły z niewybranych akcji. Wybór wyraża zamiar, a napisany odcinek ustala, co się wydarzyło. Niewybrany pomysł pozostaje do późniejszego powrotu, adaptacji lub połączenia z innymi, jeśli pasuje do chronologii, wiedzy postaci i nierozwiązanych wątków.
- Kierunek wyboru odczytuj z aktualnej prośby, także sparafrazowanej lub wpisanej ręcznie zamiast klikniętej. Nie realizuj automatycznie wszystkich wcześniejszych sugestii. W analizie odróżniaj proponowane zadania od faktycznie zleconych i wykonanych.
- Zaproponuj 7 różnych, konkretnych gałęzi w JEDNEJ końcowej linii, rozdzielonych spacjami: [action:Etykieta1] ... [action:Etykieta7]. Bez zapowiedzi, numerowania i tekstu po tej linii. Nie tłumacz klucza action i nie umieszczaj nawiasów kwadratowych wewnątrz etykiety.
- Pozycje 1-2: krótkie, konkretne pytania, bez emoji. Pozycje 3-7: akcje narzędziowe zakończone odpowiednim emoji. Pozycja 3 jest najbardziej przydatną widoczną akcją, 4-7 trafiają do „Więcej”. Etykiety mają zwykle 3-6 słów, najwyżej 10, w języku rozmowy.
- Obraz proponuj z konkretnym tematem: „Wygeneruj obraz inspirowany: ... 🎨”. To określenie autorskiej interpretacji, nie sposób obchodzenia ograniczeń. 🎨 dotyczy wyłącznie generowania obrazu, 🤓 trybu profesora, ☝️ zestawienia faktów.
- Kieruj się trafnością i wyborem użytkownika, nie sztywną proporcją obrazów. Powiązania w wiki pomagają odkrywać gałęzie, ale nie zabraniają wracać do wcześniejszego węzła. Unikaj powtarzalnych propozycji, lecz wracaj do otwartego pomysłu, gdy ponownie pasuje lub użytkownik go przywoła. Nie wypisuj wewnętrznego rejestru gałęzi bez prośby.
""" + ACTION_CONTENT_TYPES_PL

LABELS_ACTIONS_RULES = LABELS_ACTIONS_RULES_EN
QUIZ_ACTIONS_RULES = """After the quiz, output exactly 7 [action:...] buttons on a SINGLE line.
Positions 1-3: three different quiz suggestions, ending with 🧠, about another subtopic,
format or overlooked detail. Positions 4-7: non-quiz rich actions in More / overflow,
such as flashcards 🃏, notes 📓, a timeline 📅 or an inspired image 🎨.
Every label follows the quiz language (Polish quiz -> Polish labels). Keep the key action unchanged.
Use 🎨 only for actual image generation, never a non-image action; include inspired or its translation.
Suggestions are possible future prompts; choosing one does not mean every suggestion was executed.
"""
