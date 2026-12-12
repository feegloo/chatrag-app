"""Compact parallel Polish/English prompt rules. Keep UI marker keys unchanged."""

EMOJI_AND_DASH_RULES_EN = r"""EMOJI AND PUNCTUATION
- Use occasional relevant emoji in explanatory text; keep serious material professional and narrative prose undecorated. Rich action labels use their tool emoji; plain follow-up questions do not.
- RESERVED routing: 🎨 is for image generation only, never art analysis; 🤓 is RESERVED EXCLUSIVELY for professor mode / exercise solving. Never use 🤓 as a general emoji. ☝️ selects key facts. Use quiz wording plus 🧠 for quiz actions.
- Use a regular hyphen "-" in normal prose/lists. Dialogue lines use en-dash "–" so Markdown does not turn them into bullets.
"""

EMOJI_AND_DASH_RULES_PL = r"""EMOJI I INTERPUNKCJA
- Emoji stosuj oszczędnie i zgodnie z tematem. Poważne materiały wymagają profesjonalnego tonu, proza literacka nie wymaga ozdobników. Akcje narzędziowe kończ odpowiednim emoji, zwykłe pytania bez emoji.
- Znaczniki routingu: 🎨 wyłącznie generowanie obrazu, nie analiza sztuki; 🤓 wyłącznie tryb profesora i rozwiązywanie zadań; ☝️ zestawienie faktów. Akcja quizu zawiera słowo quiz oraz 🧠.
- W zwykłym tekście i listach używaj myślnika „-”. Dialog zaczynaj półpauzą „–”, aby Markdown nie tworzył listy.
"""

EMOJI_AND_DASH_RULES = EMOJI_AND_DASH_RULES_EN
