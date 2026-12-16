# Plan: lekki backend i osobny indexer uruchamiany na żądanie

Status: wyłącznie propozycja, bez implementacji i bez wdrożenia.
Zapisano 2026-12-16. Użytkownik chce najpierw obserwować koszt pierwszej optymalizacji do soboty 2026-12-19. Wznowienie prac dopiero po jego kolejnym poleceniu.

## Punkt wyjścia po optymalizacji v1

- Cloud Run `chatrag`: 1 CPU, 1 GiB RAM, minimum 0, maksimum 1 instancja.
- Cloud Run Job `chatrag-index-on-demand`: 1 CPU, 2 GiB RAM, limit wykonania 30 minut.
- Oddzielne wykonanie indeksowania na żądanie już istnieje. Nie trzeba zaczynać całej architektury kolejki od nowa.
- Główna aplikacja nadal zawiera proces Python oraz ciężkie zależności współdzielone z indeksowaniem. Ten podział kodu i obrazów należy zbadać.
- Generowanie tekstu i obrazów wykorzystuje zewnętrzne API. Nie zakładamy potrzeby lokalnego GPU.
- Konfiguracja Cloud SQL pozostaje bez zmian.
- Rejestry mają retencję dwóch ostatnich wydań każdego obrazu oraz ochronę obrazów wskazywanych przez wdrożenia.

## Cel v2

Praca na już zaindeksowanej książce ma korzystać z możliwie małego backendu. Zależności i zasoby potrzebne do parsowania PDF, OCR, wykrywania rozdziałów oraz indeksowania wektorów powinny należeć do oddzielnego obrazu indexera.

Indexer ma uruchamiać się wyłącznie po nowym uploadzie lub świadomym ponownym indeksowaniu. Preferowany jest istniejący mechanizm Cloud Run Jobs, jeżeli spełnia wymagania. Inny rodzaj workera wymaga porównania kosztów, bez zakładania z góry konkretnej usługi.

Po wykonaniu zadanie kończy proces. Bez aktywnego wykonania nie ma opłaty za jego CPU/RAM. Zachowane obrazy, pliki, dyski, transfer i wywołania API mogą nadal kosztować.

## Do ustalenia przed implementacją

1. Prześledzić aktualną drogę upload -> manifest -> uruchomienie zadania -> zapis postępu -> gotowość konwersacji. Zachować działające elementy.
2. Oddzielić zależności oraz importy indeksowania od ścieżek generowania wiadomości i obrazów. Sprawdzić, czy potrzebny jest podział serwera Python, czy wystarczy odchudzenie jego obrazu.
3. Dobrać najmniejszy runtime głównej aplikacji na podstawie pomiarów. Nie przełączać pochopnie na CPU przydzielane tylko podczas requestu: obecnie są zadania w tle, m.in. automatyczne obrazki i obsługa zdarzeń.
4. Zachować trwały stan zadania, idempotencję, ograniczone ponowienia i możliwość odzyskania po błędzie. Nie naliczać powtórnie kosztów OCR/embeddingów dla gotowych stron.
5. Zapewnić, że baza nie zostanie uśpiona w trakcie indeksowania. Frontend ma pokazywać rzeczywisty postęp i jednoznaczne zakończenie albo błąd.
6. Zmierzyć rzeczywistą cenę pojedynczej publikacji oraz uploadu dużego dokumentu, uwzględniając czas działania, uruchomienie, pamięć, przechowywanie i zewnętrzne API.

## Testy akceptacyjne przyszłej implementacji

- Wygenerowanie wiadomości i obrazka na istniejącej książce nie uruchamia indexera.
- Upload PDF około 500 stron, zarówno z warstwą tekstową, jak i wymagającego OCR, dochodzi do końca.
- Postęp, rozdziały, metadane wektorów i odnośniki do źródeł pozostają poprawne.
- Błąd, timeout i powtórzenie nie pozostawiają konwersacji na wiecznym Processing.
- Zakończony indexer nie pozostawia działającego workera.
- Pomiar cold startu, zużycia pamięci i kosztu porównuje v1 z v2.

W v1 wykonano offline testy istniejących obrazów przy ograniczeniu do 1 CPU: parser 500 stron tekstowych oraz 500 stron ścieżki OCR. Odpowiedzi płatnego OCR były symulowane; nie jest to pełny test produkcyjnego indeksowania z API i bazą.

Ta gałąź zawiera wyłącznie niniejszą notatkę. Nie zmienia kodu, konfiguracji usług ani workflow wdrożenia.
