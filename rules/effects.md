# Animacje, efekty, dźwięk

## Animacje i efekty

| # | zasada |
| --- | --- |
| EF1 | Wyliczenia w mowie ("trzy rzeczy...") lądują na ekranie jedno po drugim, na słowo. |
| EF2 | Wspomniany produkt lub narzędzie: logo wyskakuje z popem. |
| EF3 | Zbliżenie w demo UI to twarde cięcie na detal, w który się klika, a nie zoom. |
| EF4 | Demo UI kończy się 2-3 s holdem na stanie końcowym. |
| EF5 | Bez pulsowania: grafiki i teksty nie podskakują na bit muzyki ani na słowo. Ruch tylko przy wejściu i wyjściu (np. wjazd, slam, shake na wjeżdżającym tekście). |
| EF6 | Animacja grafiki nigdy nie jest ucięta: plansza (i każda inna animowana grafika) trwa do końca ostatniego ruchu - wjazd, lądowanie, przejazd odbicia GLASS, ruch kamery - i jeszcze 1 s stoi gotowa. Gdy miejsce w montażu jest krótsze, render wydłużamy (nowa nazwa pliku), a grafika zachodzi na kolejne słowa; nie przycinamy klipu. |
| EF7 | Gdy w materiale pada nasz odcinek z YouTube, pigułka to karta z wynikiem wyszukiwania tego odcinka: ciemna karta z zaokrąglonymi rogami, ramka jak w pigułce (jasnoszara, cienka) i bardzo delikatna biała poświata, w środku wiersz wyniku YouTube (miniatura z czasem, tytuł, wyświetlenia i data, kanał z logo, opis, plakietki, Rozdziały). Odcinek znajdujemy sami w wyszukiwarce YouTube i budujemy kartę w HTML z miniatury i danych, bez proszenia o screen. Wjazd od dołu jak pigułka (power3.out 0,95 s, lądowanie x0,9), pełny kadr, cień w karcie. |

## Dźwięk

| # | zasada |
| --- | --- |
| DZ1 | Muzyka: w hooku utwór z napięciem, potem spokojniejszy podkład. Poziomy: OG2. |
| DZ2 | Jedno zdarzenie UI = jeden dźwięk. Dźwięk sukcesu raz, na payoffie. W holdzie cisza. |
| DZ3 | Muzyka: 3 utwory do odsłuchu i 1 rekomendowany do akceptu. Użytkownik może podesłać linki z innym kierunkiem. |
| DZ4 | SFX dobieramy jak najdokładniej do zdarzeń; użytkownik poprawia je później w Resolve. Najpierw paczka SFX na dysku (indeks), Artlist tylko wtedy, gdy czegoś w niej brakuje. |
| DZ5 | **[flow: Resolve]** Muzyka i SFX leżą na dedykowanych trakach na 0 dB, bez duckingu i miksu. Bez Resolve: OG2. |
| DZ6 | Propozycje muzyki i SFX z Artlista pokazujemy natywnym widgetem Artlista w czacie (lista utworów z odtwarzaniem, Download, Open on Artlist), który pojawia się po wyszukaniu utworów w Artliście (get_track / search_music, search_sfx). Bez własnych widgetów, list w tekście i okna pytań. Rekomendację i uzasadnienie podajemy jednym zdaniem pod widgetem. |
| DZ7 | Gdy użytkownik zrobił dźwięk w Fairlight na którejś wersji timeline'u (traki, efekty, EQ, cięcia muzyki), kolejna wersja powstaje na duplikacie tej wersji: wideo i warstwy wymieniane, audio użytkownika zostaje, przesuwane są tylko SFX przypięte do zmienionych grafik. API Resolve nie czyta efektów traków audio, więc nie budujemy audio od nowa. |
| DZ8 | **[flow: oba]** Muzyka gra od pierwszej klatki materiału: start utworu w miejscu, gdzie gra pełnym bitem (np. na dropie), nigdy na ciszy albo intro z utworu. |
