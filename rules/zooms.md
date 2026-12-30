# Zbliżenia

| # | zasada |
| --- | --- |
| ZB1 | **[flow: Resolve]** Zbliżenia i jump cuty robimy adjustment clipami na osobnej ścieżce nad ujęciami, nigdy zoomem na samych klipach. Na ścieżce z ujęciami kadr jest stały: jedna skala na osobę, oczy zawsze na tej samej wysokości, X według RL16 (ZB6). Zbliżenie (zwykle x1,2) liczymy wokół oczu, żeby twarz tylko się powiększała, a nie przesuwała. Tytuły i napisy leżą nad adjustmentem i się nie powiększają. Wyrównanie sprawdzamy klatką przed i po każdym cięciu tej samej osoby. |
| ZB2 | Obok zbliżeń adjustmentem używamy dynamic zoom w Resolve (`DynamicZoomEnabled`, `DynamicZoomEase`). Siłę, czas i częstotliwość ustala design system. |
| ZB3 | Cięcie w mowie to przeskok kadru (zbliżenie) na słowie, a nie sucha sklejka. |
| ZB4 | Zastąpiona przez RL16: jeden stały X na osobę w całej rolce. |
| ZB5 | **[flow: oba]** Zbliżenie obok planszy pełnoekranowej (na przykład wyliczanka) kończy się albo zaczyna dokładnie na krawędzi planszy: żadnych kilku klatek szerokiego kadru między punchem a planszą (przerwa poniżej 0,6 s = przeskok). Push po planszy startuje w klatce, w której plansza schodzi. |
| ZB6 | **[flow: oba]** Jeden nieruchomy kadr na osobę przez cały materiał (w rolkach: przez całą rolkę, X liczony według RL16): twarz na środku, linia oczu zawsze na tej samej wysokości, kadr nie śledzi twarzy i nie przesuwa się na boki. Każde zbliżenie ma ten sam punkt (środek kadru na wysokości oczu) i jedną skalę. Gdy osoba wychyla się z kadru, kadr stoi, a miejsce zgłaszamy użytkownikowi. Doprecyzowuje ZB1. |

API Resolve nie wstawia adjustment clipów ani nie ustawia ich transformacji. Obejście przez DRT: `vsp zooms JOB drt` i `resolve/layers.py`.
