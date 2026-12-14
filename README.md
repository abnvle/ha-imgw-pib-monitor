# IMGW-PIB Monitor dla Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=popout&logo=homeassistantcommunitystore)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/v/release/abnvle/ha-imgw-pib-monitor?style=popout&logo=github)](https://github.com/abnvle/ha-imgw-pib-monitor/releases)
[![Downloads](https://img.shields.io/github/downloads/abnvle/ha-imgw-pib-monitor/total?style=popout&logo=github)](https://github.com/abnvle/ha-imgw-pib-monitor/releases)
[![License: MIT](https://img.shields.io/github/license/abnvle/ha-imgw-pib-monitor?style=popout&logo=opensourceinitiative)](https://github.com/abnvle/ha-imgw-pib-monitor/blob/main/LICENSE)
[![HACS Validation](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/hacs-validation.yml?label=HACS%20Validation&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/hacs-validation.yml)
[![Hassfest](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/hassfest.yml?label=Hassfest&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/hassfest.yml)
[![Tests](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/tests.yml?label=Tests&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/tests.yml)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-support-yellow?style=popout&logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/abnvle)

*[English version](README_EN.md)*

Integracja pobiera dane z Instytutu Meteorologii i Gospodarki Wodnej (IMGW-PIB) i udostępnia je w Home Assistant jako sensory, encję pogody i kamery z mapami. Działa dla dowolnego miejsca w Polsce i nie wymaga klucza API.

[![Otwórz repozytorium w HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=abnvle&repository=ha-imgw-pib-monitor&category=integration)

## Co dostajesz

- Pomiary z najbliższych stacji IMGW: synoptycznej (pogoda), meteorologicznej (pomiary co 10 minut) i wodowskazowej (stan rzeki).
- Ostrzeżenia meteorologiczne i hydrologiczne dla województwa albo powiatu.
- Opcjonalnie rozszerzone ostrzeżenia z meteo.imgw.pl, z osobnym sensorem binarnym dla każdego zjawiska.
- Opcjonalnie encję pogody z prognozą dzienną i godzinową.
- Opcjonalnie kamery z mapami: radar opadów, zdjęcia satelitarne i prognozy produkcji energii z fotowoltaiki i wiatru.

Integrację można dodać kilka razy, np. dla domu i działki. Każdy wpis ma własne stacje i ustawienia, a dane z IMGW są pobierane raz dla wszystkich wpisów.

## Zrzuty ekranu

Każda lokalizacja tworzy osobne urządzenia: stacje pomiarowe, ostrzeżenia i prognozę.

![Wpisy integracji](docs/integration_entries.png)

<table>
<tr>
<td width="50%">

**Prognoza pogody**

![Prognoza pogody](docs/weather_forecast.png)

</td>
<td width="50%">

**Ostrzeżenia meteorologiczne**

![Ostrzeżenia meteo](docs/meteo_warnings.png)

</td>
</tr>
</table>

**Dane hydrologiczne**

![Dane hydrologiczne](docs/hydro_data.png)

## Instalacja

### HACS

1. Otwórz HACS i wyszukaj **IMGW-PIB Monitor** (albo użyj przycisku powyżej).
2. Zainstaluj i uruchom ponownie Home Assistant.

Jeśli integracja nie pojawia się w wyszukiwarce, dodaj `https://github.com/abnvle/ha-imgw-pib-monitor` w HACS jako repozytorium własne (**⋮ - Custom repositories**, kategoria **Integration**).

### Ręcznie

Skopiuj katalog `custom_components/imgw_pib_monitor` do `custom_components/` w konfiguracji Home Assistant i uruchom HA ponownie.

## Konfiguracja

**Ustawienia - Urządzenia i usługi - Dodaj integrację - IMGW-PIB Monitor.** Do wyboru są dwa tryby.

**Automatyczny** bierze współrzędne z ustawień Home Assistant i szuka najbliższych stacji każdego typu w promieniu 50 km. Województwo i powiat rozpoznaje sam. Gdy zmienisz lokalizację HA, integracja przy kolejnej aktualizacji przełączy się na nowe najbliższe stacje.

**Ręczny** służy do miejsca innego niż lokalizacja HA. Wpisujesz nazwę miejscowości, wybierasz ją z listy podpowiedzi (z gminą, powiatem i województwem), a integracja szuka stacji wokół tego punktu.

W obu trybach na końcu wybierasz, co ma być włączone: dane synoptyczne, meteorologiczne, hydrologiczne, ostrzeżenia, rozszerzone ostrzeżenia, prognozę i mapy.

### Ustawienia po instalacji

Przycisk **Konfiguruj** przy wpisie integracji pozwala zmienić:

- interwał aktualizacji danych ze stacji (5-120 minut, domyślnie 30),
- filtrowanie ostrzeżeń do powiatu (dostępne, jeśli powiat został rozpoznany),
- prognozę pogody i rozszerzone ostrzeżenia (włącz/wyłącz),
- listę map,
- format map: WebP (domyślnie, ok. 4 razy mniejsze pliki) albo PNG. PNG przydaje się, gdy automatyzacja zapisuje obraz z kamery do pliku `.png`.

Przy kilku wpisach dane ze stacji są pobierane z najkrótszym interwałem spośród nich.

## Sensory

### Stacja synoptyczna (8)

Temperatura (°C), prędkość wiatru (m/s), kierunek wiatru (°), wilgotność (%), suma opadu (mm), ciśnienie (hPa). Do tego dwa sensory diagnostyczne: ID stacji i odległość od lokalizacji (km).

Atrybuty: nazwa i ID stacji, data i godzina pomiaru, współrzędne, odległość.

### Stacja meteorologiczna (10)

Temperatura powietrza i gruntu (°C), średnia i maksymalna prędkość wiatru oraz porywy w ostatnich 10 minutach (m/s), kierunek wiatru (°), wilgotność (%), opad z 10 minut (mm). Diagnostyczne: ID stacji i odległość.

### Stacja hydrologiczna (10)

| Sensor | Jednostka / wartości |
|---|---|
| Stan wody | cm |
| Przepływ | m³/s |
| Temperatura wody | °C |
| Stan poziomu wody | low, medium, high, warning, alarm i inne |
| Trend poziomu wody | od strongly_falling do strongly_rising |
| Ile do stanu ostrzegawczego | cm |
| Ile do stanu alarmowego | cm |
| Status alarmu | none, warning, alarm |
| ID stacji, odległość | diagnostyczne |

Sensor stanu wody ma w atrybutach progi: `warning_level` i `alarm_level`.

Głównym źródłem jest hydro-back.imgw.pl, czyli backend portalu hydro.imgw.pl. Gdy hydro-back nie odpowiada, integracja przełącza się na publiczne API danepubliczne.imgw.pl i wraca do hydro-back, gdy ten znów działa. W trybie zapasowym stan wody, progi, przepływ i temperatura wody działają normalnie. Trend jest wtedy nieznany, a stan poziomu pokazuje tylko „ostrzegawczy” i „alarmowy” wyliczone z progów. Źródło widać w danych stacji jako `data_source` (`hydro-back` albo `danepubliczne`).

### Ostrzeżenia meteorologiczne i hydrologiczne (po 8)

Liczba aktywnych ostrzeżeń, najwyższy stopień, a dla najpoważniejszego ostrzeżenia: nazwa zdarzenia, stopień, prawdopodobieństwo, początek i koniec ważności oraz treść (do 255 znaków). Pełna lista aktywnych ostrzeżeń jest w atrybucie `warnings` sensora z liczbą ostrzeżeń.

Ostrzeżenia meteo są filtrowane po kodzie TERYT województwa albo powiatu. Ostrzeżenia hydro nie mają kodów TERYT, więc przy filtrowaniu po powiecie integracja szuka nazwy powiatu w opisie obszarów. Jeśli w opisie jej nie ma, ostrzeżenie nie zostanie dopasowane.

### Rozszerzone ostrzeżenia z meteo.imgw.pl (6 sensorów i 38 sensorów binarnych)

To osobne źródło, bardziej szczegółowe niż standardowe ostrzeżenia. Rozróżnia ostrzeżenia **obecne** (wydane, także na później) i **aktywne** (obowiązujące teraz).

Sensory: liczba ostrzeżeń, najwyższy stopień i lista kodów zjawisk, każde w wersji „obecne” i „aktywne”.

Sensory binarne: po jednym dla każdego stopnia (1, 2, 3) i każdego z 16 zjawisk, znowu w wersji „obecne” i „aktywne”. W atrybutach są stopień, prawdopodobieństwo, daty ważności i treść SMS.

| Kod | Zjawisko | Kod | Zjawisko |
|---|---|---|---|
| BU | Burze | PR | Przymrozki |
| BG | Burze z gradem | RO | Roztopy |
| IS | Intensywne opady śniegu | DB | Silny deszcz z burzami |
| ID | Intensywne opady deszczu | MG | Gęsta mgła |
| MS | Mgła osadzająca szadź | MR | Silny mróz |
| OB | Oblodzenie | SW | Silny wiatr |
| OM | Opady marznące | UP | Upał |
| OS | Opady śniegu | ZZ | Zawieje i zamiecie śnieżne |

## Prognoza pogody

Encja `weather.*` z bieżącymi warunkami (temperatura, odczuwalna, wilgotność, ciśnienie, wiatr i porywy, zachmurzenie), prognozą godzinową i dzienną. Prognoza dzienna łączy wpisy dzienne i nocne w jeden dzień z temperaturą maksymalną i minimalną. W atrybutach są m.in. opady, wschód i zachód słońca oraz model prognozy.

Prognoza pochodzi z IMGW API Proxy i jest odświeżana nie częściej niż co 10 minut, nawet gdy interwał wpisu jest krótszy. Model IMGW i tak zmienia się raz na godzinę.

## Mapy (kamery)

Każda wybrana mapa to osobna encja `camera.*`: obraz 800×800 px z podkładem OpenStreetMap, danymi IMGW, legendą, godziną i znacznikiem lokalizacji. Obrazy generuje IMGW API Proxy.

| Grupa | Mapy | Odświeżanie |
|---|---|---|
| Radar | Odbiciowość (CMAX), opad (SRI), suma opadu z godziny (PAC) | co 5 min |
| Satelita | Kolory naturalne, zachmurzenie w podczerwieni (działa też w nocy), para wodna, typy chmur | co 10 min |
| OZE | Prognoza produkcji z fotowoltaiki i z wiatru (% mocy nominalnej) | co 30 min |
| OZE, animacje | Te same prognozy jako GIF na 24 godziny do przodu | co 30 min |

Prognozy OZE pochodzą z modelu ECMWF IFS (9 km), są takie same jak na meteo.imgw.pl i zmieniają się co pełną godzinę.

<table>
<tr>
<td width="50%">

**Prognoza produkcji z fotowoltaiki (24 h)**

![Animacja PV](docs/pv_animation.gif)

</td>
<td width="50%">

**Prognoza produkcji z wiatru (24 h)**

![Animacja wiatr](docs/wind_animation.gif)

</td>
</tr>
</table>

Atrybuty kamer: współrzędne lokalizacji, produkt i czas obrazu.

## Jak często i co jest pobierane

Dane ze stacji (synop, meteo, hydro, ostrzeżenia) pobiera jeden wspólny koordynator dla wszystkich wpisów. Każde źródło ma minimalny odstęp między pobraniami, dopasowany do tego, jak często IMGW je aktualizuje. Krótszy interwał w ustawieniach nie spowoduje częstszych zapytań:

| Źródło | Nie częściej niż co |
|---|---|
| Dane meteorologiczne | 10 min |
| Dane hydrologiczne | 15 min |
| Dane synoptyczne, ostrzeżenia | 30 min |
| Rozszerzone ostrzeżenia | 60 min |

Przy danych z hydro-back integracja dodatkowo pobiera przepływ i temperaturę wody osobno dla każdej wybranej stacji.

Mapy i prognoza są pobierane warunkowo: jeśli obraz albo prognoza się nie zmieniły, serwer odpowiada „bez zmian” i nic nie jest przesyłane. Gdy obraz nie zmienia się kilka razy z rzędu, kamera odpytuje rzadziej. Interwały mają losowe przesunięcie o kilka procent, żeby instalacje nie pytały serwera w tej samej sekundzie. Gdy serwer jest przeciążony i odpowie 429 albo 503, integracja czeka tyle, ile każe serwer (od 30 sekund do 30 minut).

## Gdy IMGW albo serwer nie odpowiada

- Sensory, encja pogody i kamery nie znikają. Jeśli źródło nie działa przy starcie Home Assistant, encje pojawiają się jako niedostępne i same się wypełnią, gdy dane wrócą. Nie trzeba przeładowywać integracji.
- Nieudane pobranie nie kasuje danych. Zostają ostatnie poprawne wartości, a integracja próbuje ponownie w następnym cyklu.
- Kamera przy błędzie pokazuje ostatni pobrany obraz.
- Sensor stacji, dla której w danych nie ma pomiaru, jest niedostępny.

## Co jest wysyłane do serwerów

- Do IMGW: zwykłe zapytania o listy stacji i ostrzeżeń, bez Twojej lokalizacji.
- Do IMGW API Proxy (`imgw-api-proxy.evtlab.pl`), przy prognozie i mapach: współrzędne zaokrąglone do trzech miejsc po przecinku (ok. 110 m) i nagłówek `User-Agent` z wersją integracji. Przy konfiguracji proxy obsługuje też wyszukiwanie miejscowości.
- Do OpenStreetMap Nominatim: współrzędne HA, tylko podczas konfiguracji w trybie automatycznym (i jednorazowo przy migracji starych wpisów), żeby ustalić nazwę miejscowości i powiat.

## Przykłady automatyzacji

Identyfikatory encji zależą od nazwy urządzenia, więc podmień je na swoje (Ustawienia - Encje).

Powiadomienie o ostrzeżeniu meteorologicznym:

```yaml
automation:
  - alias: "Ostrzeżenie IMGW"
    trigger:
      - platform: numeric_state
        entity_id: sensor.imgw_auto_discovery_warnings_meteo_count
        above: 0
    action:
      - service: notify.mobile_app
        data:
          title: "Ostrzeżenie meteorologiczne"
          message: >
            {{ states('sensor.imgw_auto_discovery_warnings_meteo_latest_event') }},
            stopień {{ states('sensor.imgw_auto_discovery_warnings_meteo_latest_level') }}
```

Wysoki stan rzeki:

```yaml
automation:
  - alias: "Wysoki stan wody"
    trigger:
      - platform: state
        entity_id: sensor.imgw_auto_discovery_water_level_alarm
        to: "alarm"
    action:
      - service: notify.mobile_app
        data:
          title: "Stan alarmowy na rzece"
          message: "Stan wody: {{ states('sensor.imgw_auto_discovery_water_level') }} cm"
```

## Rozwiązywanie problemów

**Nie znaleziono stacji w okolicy.** Sprawdź współrzędne w ustawieniach HA albo użyj trybu ręcznego i wpisz najbliższą większą miejscowość. Stacji hydrologicznych nie ma wszędzie.

**Sensor jest niedostępny albo nie ma wartości.** Nie każda stacja mierzy wszystkie parametry, a IMGW czasem zwraca puste pola. Jeśli niedostępne są wszystkie sensory danego typu, źródło IMGW najpewniej nie działa: w logach HA będzie ostrzeżenie z nazwą źródła.

**Ostrzeżenia hydro nie są filtrowane po powiecie.** Działa to tylko wtedy, gdy nazwa powiatu występuje w opisie obszaru ostrzeżenia. Możesz wyłączyć filtrowanie po powiecie i zostać przy województwie.

**Kamera pokazuje stary obraz.** Najpewniej IMGW nie opublikował nowszego. Czas obrazu widać w atrybucie `image_timestamp`.

## Źródła danych

| Dane | Adres |
|---|---|
| Synop, meteo, ostrzeżenia | `danepubliczne.imgw.pl/api/data/{synop, meteo, warningsmeteo, warningshydro}` |
| Hydro (główne) | `hydro-back.imgw.pl/list/hydro`, `/station/hydro/discharge`, `/station/hydro/water-temperature` |
| Hydro (zapasowe) | `danepubliczne.imgw.pl/api/data/hydro` |
| Rozszerzone ostrzeżenia | `meteo.imgw.pl/api/meteo/messages/v1/osmet/latest/osmet-teryt` |
| Prognoza, mapy, wyszukiwanie, współrzędne stacji synop | `imgw-api-proxy.evtlab.pl` |

> Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej - Państwowy Instytut Badawczy.

Szczegóły techniczne są w pliku [ARCHITECTURE.md](ARCHITECTURE.md).

## Autor

Łukasz Kozik - [lkozik@evilit.pl](mailto:lkozik@evilit.pl)

Dziękuję [Allon](https://github.com/AllonGit/) za pomoc przy tworzeniu integracji.

## Licencja

[MIT](https://github.com/abnvle/ha-imgw-pib-monitor/blob/main/LICENSE)
