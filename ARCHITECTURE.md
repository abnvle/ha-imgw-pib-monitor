# IMGW-PIB Monitor - architektura

*[English version](ARCHITECTURE_EN.md)*

Ten dokument opisuje, jak integracja jest zbudowana: skąd bierze dane, jak często je pobiera i co się dzieje, gdy źródło nie działa. Opis funkcji dla użytkownika jest w [README.md](README.md).

## Pliki

```
custom_components/imgw_pib_monitor/
├── __init__.py       start i wyładowanie wpisu, migracje konfiguracji
├── config_flow.py    konfiguracja (tryb automatyczny i ręczny) oraz ustawienia
├── coordinator.py    koordynatory: globalny, wpisu, prognozy i map
├── api.py            klient API IMGW (danepubliczne, hydro-back, meteo.imgw.pl)
├── proxy.py          wspólna obsługa zapytań do IMGW API Proxy
├── sensor.py         sensory stacji i ostrzeżeń
├── binary_sensor.py  sensory binarne rozszerzonych ostrzeżeń
├── weather.py        encja pogody
├── camera.py         kamery z mapami
├── utils.py          geokodowanie, odległość (haversine)
├── const.py          stałe, adresy API, interwały, współrzędne stacji synop
├── strings.json, translations/pl.json, translations/en.json
└── brand/            ikony integracji
```

## Przepływ danych

```
                 IMGW (danepubliczne, hydro-back, meteo.imgw.pl)
                                  │
                    ImgwGlobalDataCoordinator      jeden na całą instalację HA
                                  │
          ┌───────────────────────┼───────────────────────┐
  ImgwDataUpdateCoordinator   (wpis 2)               (wpis N)    jeden na wpis
          │
   sensor, binary_sensor

                 IMGW API Proxy (imgw-api-proxy.evtlab.pl)
                                  │
          ┌───────────────────────┼────────────────────────┐
  ImgwForecastCoordinator  ImgwRadarCoordinator   ImgwRadarAnimCoordinator
          │                (jeden na mapę)        (jeden na animację)
       weather                  camera                  camera
```

Dane ze stacji i ostrzeżenia idą prosto z IMGW. Prognoza, mapy, wyszukiwanie miejscowości i współrzędne stacji synoptycznych idą przez IMGW API Proxy, osobny serwis, który składa obrazy map i przelicza prognozę.

## Start wpisu (`async_setup_entry`)

1. Jeśli nie ma jeszcze koordynatora globalnego, powstaje. Jeśli jest, jego interwał zostaje ustawiony na najkrótszy interwał spośród wszystkich wpisów.
2. Powstaje koordynator wpisu i wykonuje pierwsze odświeżenie.
3. Jeśli prognoza jest włączona, powstaje koordynator prognozy. Jeśli nie, z rejestru usuwane są pozostałości po encji pogody.
4. Dla każdej wybranej mapy powstaje koordynator mapy albo animacji. Kamery map, których już nie wybrano, są usuwane z rejestru.
5. Platformy (`sensor`, `binary_sensor`, `weather`, `camera`) dostają swoje koordynatory.
6. Zmiana ustawień przeładowuje wpis.

Wszystkie koordynatory robią pierwsze odświeżenie przez `async_refresh()`, a nie `async_config_entry_first_refresh()`. Ta druga metoda przy błędzie rzuca wyjątek, a wtedy HA albo ponawia start całego wpisu, albo (przy prognozie i mapach, gdzie wyjątek był łapany) platforma nie powstawała do przeładowania. Teraz awaria IMGW albo proxy przy starcie daje encje niedostępne, a koordynator ponawia pobieranie w swoim zwykłym interwale.

Przy wyładowaniu ostatniego wpisu koordynator globalny jest usuwany. Przy wyładowaniu jednego z kilku jego interwał jest przeliczany na nowo.

## Koordynator globalny (`ImgwGlobalDataCoordinator`)

Pobiera pełne listy ze wszystkich źródeł, z których korzystają sensory. Każde źródło ma własny minimalny odstęp (TTL). W cyklu pobierane są tylko te, którym TTL minął. Reszta pochodzi z pamięci.

| Źródło | Metoda API | TTL |
|---|---|---|
| Synop | `get_all_synop_data` | 30 min |
| Hydro | `get_all_hydro_data` | 15 min |
| Meteo | `get_all_meteo_data` | 10 min |
| Ostrzeżenia meteo | `get_warnings_meteo` | 30 min |
| Ostrzeżenia hydro | `get_warnings_hydro` | 30 min |
| Rozszerzone ostrzeżenia | `get_enhanced_warnings_meteo` | 60 min, tylko gdy któryś wpis je ma |

Zapytania idą równolegle, najwyżej dwa naraz (semafor). Koordynatory wpisów wołają `async_fetch_data()`, która pod blokadą zwraca dane sprzed mniej niż 30 sekund zamiast pytać ponownie. Kilka wpisów odświeżanych w tym samym momencie daje więc jedno pobranie.

Gdy pobranie źródła się nie uda, w pamięci zostają ostatnie poprawne dane, a czas pobrania się nie zmienia, więc źródło jest ponawiane w następnym cyklu, a nie dopiero po TTL. Za błąd uznawany jest wyjątek API albo pusta lista stacji (synop, hydro, meteo), bo te listy nigdy nie są puste. Pusta lista ostrzeżeń jest poprawną odpowiedzią i nadpisuje poprzednią. Jeśli źródło nie miało jeszcze żadnych danych, dostaje wartość domyślną (pustą listę albo słownik). `UpdateFailed` pojawia się dopiero wtedy, gdy puste są wszystkie źródła.

Współrzędne stacji synoptycznych (API IMGW ich nie podaje) są pobierane raz z proxy (`/stations/synop`). Gdy proxy nie odpowie, używana jest lista wpisana w `const.py` (62 stacje).

## Dane hydrologiczne: dwa źródła

`ImgwApiClient.get_all_hydro_data()` najpierw pyta hydro-back (`/list/hydro`). Wynik jest używany, jeśli jest niepustą listą.

W przeciwnym razie klient pobiera `danepubliczne.imgw.pl/api/data/hydro` i przez `convert_public_hydro()` przekłada każdy rekord na kształt z hydro-back:

| Pole hydro-back | Skąd w danepubliczne |
|---|---|
| `code`, `name`, `river`, `province`, `latitude`, `longitude` | identyfikator, nazwa, rzeka, województwo, współrzędne stacji |
| `currentState` | stan wody i data pomiaru |
| `alarmValue`, `warningValue` | stan alarmowy i ostrzegawczy |
| `statusCode` | `alarm` lub `warning`, gdy stan przekracza próg, w innym przypadku brak |
| `flow`, `waterTemperature` | przepływ i temperatura wody z datami |

Rekord dostaje też pole `_source = "danepubliczne"`, a koordynator wpisu zapisuje je w danych stacji jako `data_source`. Kody stacji są w obu źródłach takie same, więc skonfigurowane stacje działają bez zmian. Trendu w danych zapasowych nie ma. Daty z danepubliczne nie mają strefy czasowej i są przekazywane bez niej.

Klient zapisuje, które źródło obsłużyło ostatnie pobranie, i loguje tylko zmianę źródła, a nie każde pobranie.

Przy danych z hydro-back koordynator wpisu pobiera dodatkowo dla każdej wybranej stacji przepływ (`/station/hydro/discharge`) i temperaturę wody (`/station/hydro/water-temperature`). Przy danych zapasowych te zapytania są pomijane, bo obie wartości są już w rekordzie.

## Koordynator wpisu (`ImgwDataUpdateCoordinator`)

Interwał ustawia użytkownik (5-120 minut, domyślnie 30). W każdym cyklu koordynator:

1. bierze dane z koordynatora globalnego,
2. w trybie automatycznym sprawdza, czy zmieniła się lokalizacja HA, i w razie potrzeby wybiera nowe najbliższe stacje oraz województwo,
3. wybiera rekordy swoich stacji i parsuje je (`_parse_synop`, `_parse_hydro`, `_parse_meteo`, z bezpieczną konwersją liczb),
4. liczy odległości do stacji,
5. uzupełnia dane hydro o przepływ i temperaturę wody,
6. filtruje ostrzeżenia po województwie albo powiecie.

Ostrzeżenia meteo mają kody TERYT i są filtrowane po prefiksie kodu. Ostrzeżenia hydro mają tylko opis obszarów, więc przy filtrowaniu po powiecie koordynator szuka w opisie nazwy powiatu.

## Zapytania do IMGW API Proxy (`proxy.py`)

Wszystkie zapytania do proxy przechodzą przez jeden moduł:

- nagłówek `User-Agent: HomeAssistant-IMGW-PIB-Monitor/<wersja>` (serwer może odróżnić wersje integracji),
- współrzędne zaokrąglone do 3 miejsc po przecinku, ok. 110 m (proxy i tak dzieli mapy na komórki siatki 0,01° i 0,05°),
- `If-None-Match` z ETagiem z poprzedniej odpowiedzi. Odpowiedź 304 nie ma treści, a koordynator zostaje przy tym, co ma,
- żadnych parametrów ani nagłówków omijających cache,
- przy 429 i 503 następna próba po czasie z `Retry-After`, ograniczonym do 30 sekund-30 minut (domyślnie 120 sekund),
- losowe przesunięcie interwałów o ±10%.

## Prognoza (`ImgwForecastCoordinator`)

Pobiera `/forecast`. Interwał to większa z wartości: interwał wpisu albo 10 minut. Po dwóch kolejnych odpowiedziach bez zmian (304 albo ta sama treść) wydłuża się do 6 razy tyle, najwyżej do godziny. Pierwsza zmiana przywraca interwał bazowy. Przy błędzie sieci albo kodzie innym niż 200 zostaje ostatnia prognoza. `UpdateFailed` pojawia się tylko wtedy, gdy prognozy nie było jeszcze nigdy.

## Mapy (`ImgwRadarCoordinator`, `ImgwRadarAnimCoordinator`)

Obie klasy dziedziczą po `_ProxyImageCoordinator`, który pobiera obraz z `/radar`, trzyma ETag, bajty obrazu, typ (`image/png`, `image/webp`, `image/gif`) i czas obrazu z nagłówka `X-Radar-Timestamp`.

| Mapy | Interwał bazowy | Najdłuższy |
|---|---|---|
| Radar | 5 min | 10 min |
| Satelita | 10 min | 10 min |
| OZE (obraz statyczny) | 30 min | 30 min |
| OZE (animacja 24 h) | 30 min | 30 min |

Interwał rośnie do najdłuższego po dwóch kolejnych obrazach bez zmian. Mapy radarowe i satelitarne są pobierane jako WebP (`format=webp`), chyba że użytkownik wybrał PNG. Starsza wersja proxy, która nie zna WebP, odda PNG, a typ obrazu w kamerze pójdzie za odpowiedzią.

Gdy proxy odda obraz zastępczy (`X-Cache: STALE`, bo nie zdążyło wygenerować aktualnego), jego ETag nie jest zapamiętywany. Inaczej kolejne zapytanie dostałoby 304 i kamera zostałaby przy starym obrazie.

Przy błędzie zostaje ostatni obraz. Bez żadnego obrazu błąd, 429 i 503 dają `UpdateFailed`, więc kamera jest niedostępna, a nie pusta.

## Encje

### Sensory (`sensor.py`)

`ImgwSensorEntity` czyta dane swojej stacji z koordynatora wpisu przez opisy `ImgwSensorEntityDescription` (`value_fn`, `extra_attrs_fn`). Identyfikator to `<entry_id>_<stacja>_<klucz>`, a dla ostrzeżeń `<entry_id>_<klucz>`.

Sensor powstaje przy starcie platformy, jeśli spełnia któryś z warunków:
- ma teraz wartość,
- ma flagę `always_create` (dla stacji tylko wtedy, gdy stacja ma dane),
- był już wcześniej zarejestrowany w rejestrze encji.

Ostatni warunek sprawia, że sensory nie znikają, gdy źródło nie działa przy starcie HA albo gdy dana wartość jest chwilowo pusta (np. trend przy zapasowym źródle hydro). Bez niego HA pokazywałby je jako „nie są już dostarczane” aż do przeładowania. Nowa instalacja nie dostaje sensorów, dla których nigdy nie było danych.

Sensor stacji jest dostępny, gdy koordynator ma dane i jest w nich jego stacja. Teksty ostrzeżeń są obcinane do 255 znaków w stanie i do 500 w atrybutach, żeby nie puchła baza HA.

### Sensory binarne (`binary_sensor.py`)

38 sensorów dla rozszerzonych ostrzeżeń: 3 stopnie i 16 zjawisk (`PHENOMENON_CODES` w `const.py`), każdy w wersji „obecne” i „aktywne”. Powstają zawsze, gdy rozszerzone ostrzeżenia są włączone. Bez danych są wyłączone.

### Pogoda (`weather.py`)

`ImgwWeatherEntity` zamienia ikonę IMGW na stan HA (`ICON_TO_CONDITION`). Prognoza dzienna łączy wpisy dzienny i nocny w jeden dzień. Wszystkie właściwości działają przy braku danych.

### Kamery (`camera.py`)

`ImgwRadarCamera` i `ImgwRadarAnimCamera` zwracają bajty obrazu z koordynatora. Klasa `Camera` w HA ustawia `self.content_type` w konstruktorze i czyta go zaraz po `async_camera_image()`, więc kamera przepisuje typ z koordynatora przy każdym obrazie. Atrybut `_attr_content_type` nie jest przez HA używany.

## Konfiguracja (`config_flow.py`)

Tryb automatyczny: współrzędne z HA, nazwa miejscowości z OpenStreetMap Nominatim, a z niej przez wyszukiwarkę proxy (`/search`) powiat z kodem TERYT i województwo. Gdy to się nie uda, województwo jest ustalane po najbliższej stolicy województwa (`VOIVODESHIP_CAPITALS`). Stacje: najbliższa każdego typu w promieniu 50 km, liczona wzorem haversine.

Tryb ręczny: użytkownik wpisuje nazwę, proxy zwraca do 50 propozycji z gminą, powiatem, województwem, kodem TERYT i rangą miejscowości (wyższa ranga wyżej na liście). Dalej jak w trybie automatycznym, tylko od wybranego punktu.

Wersja wpisu konfiguracji to 12. `async_migrate_entry` podnosi starsze wpisy krok po kroku. Ostatnie kroki: 9 dodaje rozszerzone ostrzeżenia, 10 filtrowanie po powiecie (z jednorazowym rozpoznaniem powiatu), 11 i 12 przechodzą z jednej mapy (`radar_type`) na listę map (`radar_products`). Format map (`radar_webp`) nie wymaga migracji: brak klucza oznacza WebP.

## Obsługa błędów w skrócie

| Sytuacja | Co się dzieje |
|---|---|
| Jedno źródło IMGW nie odpowiada | Ostatnie dane zostają, ponowienie w następnym cyklu |
| Wszystkie źródła puste | `UpdateFailed`, sensory niedostępne, koordynator ponawia |
| hydro-back nie działa | Dane hydro z danepubliczne |
| Awaria przy starcie HA | Encje powstają niedostępne i same się wypełniają |
| Proxy: błąd lub timeout | Zostaje ostatnia prognoza lub obraz |
| Proxy: 429 lub 503 | Przerwa według `Retry-After` |
| Brak stacji w danych | Jej sensory niedostępne |

## Adresy

| Dane | Adres |
|---|---|
| Synop | `https://danepubliczne.imgw.pl/api/data/synop` |
| Meteo | `https://danepubliczne.imgw.pl/api/data/meteo` |
| Ostrzeżenia meteo | `https://danepubliczne.imgw.pl/api/data/warningsmeteo` |
| Ostrzeżenia hydro | `https://danepubliczne.imgw.pl/api/data/warningshydro` |
| Hydro, zapas | `https://danepubliczne.imgw.pl/api/data/hydro` |
| Hydro, lista stacji | `https://hydro-back.imgw.pl/list/hydro` |
| Hydro, przepływ | `https://hydro-back.imgw.pl/station/hydro/discharge?id=...` |
| Hydro, temperatura wody | `https://hydro-back.imgw.pl/station/hydro/water-temperature?id=...` |
| Rozszerzone ostrzeżenia | `https://meteo.imgw.pl/api/meteo/messages/v1/osmet/latest/osmet-teryt` |
| Prognoza | `https://imgw-api-proxy.evtlab.pl/forecast?lat=...&lon=...` |
| Mapy | `https://imgw-api-proxy.evtlab.pl/radar?lat=...&lon=...&product=...[&format=webp][&animate=24]` |
| Wyszukiwanie miejscowości | `https://imgw-api-proxy.evtlab.pl/search?name=...` |
| Współrzędne stacji synop | `https://imgw-api-proxy.evtlab.pl/stations/synop` |
| Nazwa miejscowości (tylko konfiguracja) | `https://nominatim.openstreetmap.org/reverse` |

## Wymagania i testy

Home Assistant 2024.1 lub nowszy. Integracja nie ma własnych zależności: korzysta z `aiohttp` i `voluptuous` dostarczanych z HA.

Testy są w katalogu `tests/` (pytest, pytest-asyncio) i działają w CI na Pythonie 3.13 (ostatni Home Assistant dla tej wersji, 2026.2) i 3.14 (aktualny Home Assistant). `test_contract.py` sprawdza na żywo, czy odpowiedzi API IMGW mają oczekiwany kształt. Pozostałe testy działają bez sieci. Szczegóły w [tests/README.md](tests/README.md).
