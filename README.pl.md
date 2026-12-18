# technics-a1000-eq

*[English version: README.md](README.md)*

Proste narzędzie wiersza poleceń na macOS do własnych presetów EQ w słuchawkach **Technics EAH-A1000**.

Aplikacja Technics Audio Connect daje 8 suwaków na stałych częstotliwościach. Pod spodem
słuchawki mają korektor parametryczny. To narzędzie pozwala dodać pasma, których aplikacja nie
pokazuje, na przykład wąskie cięcie w miejscu, do którego nie sięga żaden suwak, albo zastąpić
suwaki maksymalnie 11 własnymi pasmami parametrycznymi (15 do przesłuchania przez `live`). Presety nadal
przełączasz w aplikacji.

Co potrafi:

- odczytać firmware, baterię i wszystkie trzy sloty Custom oraz zachować ich kopię (tylko odczyt);
- przygotować preset z Twoich suwaków i dodatkowych pasm albo z maksymalnie 11 własnych pasm (15 przez `live`);
- zapisać preset w **Custom 1 albo 2**, sprawdzić zapis ponownym odczytem i od razu go włączyć;
- w każdej chwili przywrócić oryginalny slot;
- przełączyć aktywny preset Custom.

**Do Custom 3 narzędzie nigdy nic nie zapisuje.** Zostaw go jako nietknięty preset zapasowy.

> **Nieoficjalne, bez gwarancji.** Narzędzie nie jest powiązane z Panasonic ani Technics. Zapisuje
> dane w pamięci ustawień słuchawek. Odrzuca wszystko spoza krótkiej listy dozwolonych operacji
> i trzyma kopie zapasowe, ale używasz go na własne ryzyko.

## Stan

Sprawdzone na jednym egzemplarzu EAH-A1000 z firmware **JPC1ZB 1.020**, na macOS (Mac z
procesorem Intel), z Pixelem z aplikacją Technics Audio Connect. Polecenia, które coś zmieniają
(`write`, `restore`, `select`, `live`), odmawiają pracy przy innym firmware, chyba że dodasz
`--unverified-firmware`. Ta flaga nie rozszerza listy dozwolonych operacji: zapisać można wyłącznie klucze slotów EQ, i to tylko w dokładnie znanych rozmiarach.
Jeśli spróbujesz z innym firmware albo modelem, załóż zgłoszenie (issue) z wynikiem `probe`.

Jeszcze nie sprawdzone na słuchawkach: zapis 11 pasm do slotu, 12–15 pasm przez `live` (limit
15 pasm zmierzono na EAH-AZ100) oraz przepisany w tej wersji kod połączenia (przechodzi te same
testy na symulowanym urządzeniu). Chętnie przyjmę zgłoszenia.

## Jak to działa

Narzędzie otwiera kanał szeregowy słuchawek (RFCOMM) przez mały pomocniczy program w Swifcie
(`bridge/`). Rozmawia z nimi protokołem Airoha RACE, tym samym co aplikacja. Każdy slot Custom
to w pamięci ustawień dwa rekordy:

- **współczynniki:** to, co faktycznie odtwarza procesor dźwięku: aplikacja zapisuje 9 pasm, to narzędzie do 11;
- **rekord UI:** to, co wyświetla aplikacja; zawsze 9 pasm z aplikacji.

Narzędzie zapisuje swoje współczynniki razem z 9-pasmowym rekordem UI w formacie aplikacji,
dzięki czemu aplikacja działa dalej. Dodatkowych pasm po prostu w niej nie widać.

## Co naprawdę robią suwaki aplikacji

8 suwaków to stałe filtry. Aplikacja zamienia je na 9 pasm. Pasmo *peaking* to „dzwon” wokół
jednej częstotliwości; *półka niskotonowa* (low shelf) podnosi albo obniża wszystko poniżej swojej
częstotliwości, a *półka wysokotonowa* (high shelf) wszystko powyżej; im wyższe *Q*, tym węższe
pasmo.

| Suwak | Filtr | Q | Szerokość |
|---|---|---|---|
| 110 Hz | półka niskotonowa przy 110 Hz oraz ukryte pasmo peaking przy 20 Hz | 1 | półka; pasmo 20 Hz około 1,4 oktawy |
| 250, 500, 1k | peaking | 3 | około 0,5 oktawy |
| 2.5k, 4k, 8k, 12k | peaking | 3,5 | około 0,4 oktawy |

Co z tego wynika:

- **Suwak 110 Hz to półka basowa.** Ustawiony na +6 podnosi poziom przy 50 Hz o około 5,9 dB,
  ale przy samych 110 Hz tylko o 2,9 dB. Ukryte pasmo przy 20 Hz dostaje minus połowę wartości
  tego suwaka, więc na samym dole podbicie słabnie: w tym przykładzie +3,1 dB przy 20 Hz zamiast
  około +6.
- **Między suwakami są luki.** Pasma są wąskie, więc przestrzeń między dwoma suwakami jest
  prawie poza zasięgiem. Gdy 4k i 8k są na +6, poziom w zakresie 5–6,3 kHz rośnie tylko o około 1,5–2 dB;
  gdy 1k i 2.5k są na +6, w okolicach 1,5 kHz o około 1,3 dB. Do podbicia albo cięcia w takiej
  luce służy dodatkowe pasmo.
- Każdy preset Custom jest liczony ze stałym wzmocnieniem wstępnym −7,5 dB, a współczynniki są
  zapisane dla czterech częstotliwości próbkowania (44,1, 48, 88,2 i 96 kHz).

## Wymagania

- macOS z Xcode Command Line Tools (`xcode-select --install`), potrzebnymi do `swiftc`
- Python 3.9 lub nowszy (wystarczy systemowy `python3`); nic więcej nie trzeba instalować

## Instalacja

```sh
git clone https://github.com/adriank1410/technics-a1000-eq.git
cd technics-a1000-eq
swiftc -O -framework IOBluetooth -framework Foundation bridge/rfcomm_bridge.swift -o bridge/rfcomm_bridge
```

1. Sparuj słuchawki z Makiem (Ustawienia systemowe → Bluetooth) i połącz je.
2. Na telefonie **wyłącz Bluetooth**. Samo zamknięcie aplikacji nie zawsze wystarcza. Kanał może
   zająć tylko jedno urządzenie, więc przy włączonym Bluetooth w telefonie zobaczysz błąd
   `connect failed: 0xe00002bc`.
3. Odczytaj adres słuchawek:
   `system_profiler SPBluetoothDataType | grep -A3 "EAH-A1000"`
4. Polecenia uruchamiaj w **Terminalu albo iTermie**. Przy pierwszym uruchomieniu macOS zapyta,
   czy zezwolić temu programowi na dostęp do Bluetooth. Zezwól. Jeśli odmówisz, program pomocniczy
   zakończy działanie z kodem 134. Dostęp włączysz w Ustawieniach systemowych → Prywatność i ochrona → Bluetooth.

## Użycie

W przykładach jest adres `AA:BB:CC:DD:EE:FF`. Wpisz w to miejsce adres swoich słuchawek.

```sh
# 1. Odczytaj wszystko i zachowaj kopię (nic nie zapisuje). Zacznij od tego.
python3 -m a1000eq probe AA:BB:CC:DD:EE:FF

# 2. Przygotuj preset: suwaki z oryginalnego Custom 3 (z pierwszej kopii), 8k na 0
#    i dodatkowe cięcie przy 6250 Hz, -3 dB, Q 3.
python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF moje-ciecie \
    --base-slot 3 --set 8k=0 --extra 6250:-3:3

# 3. Zapisz go w Custom 1 i od razu włącz Custom 1.
python3 -m a1000eq write AA:BB:CC:DD:EE:FF --slot 1 --preset moje-ciecie --select

# Pozostałe polecenia
python3 -m a1000eq presets AA:BB:CC:DD:EE:FF                 # presety przygotowane dla tych słuchawek
python3 -m a1000eq check AA:BB:CC:DD:EE:FF --slot 1           # co jest teraz w slocie (tylko odczyt)
python3 -m a1000eq select AA:BB:CC:DD:EE:FF --slot 2          # przełącz preset
python3 -m a1000eq live AA:BB:CC:DD:EE:FF --preset moje-ciecie  # wypróbuj preset; działa do przełączenia presetu albo wyłączenia słuchawek
python3 -m a1000eq restore AA:BB:CC:DD:EE:FF --slot 1         # przywróć oryginalny slot
```

Opcje `make-preset`:

- `--base-slot N` albo `--sliders "2 0 1 2 -3 2 0 -7"` (jedno z nich jest wymagane, albo `--band`, patrz niżej): suwaki z oryginalnego Custom N albo wszystkie 8 suwaków podane ręcznie, w kolejności 110, 250, 500, 1k, 2.5k, 4k, 8k, 12k;
- `--set 12k=-6`: zmiana jednego suwaka (można powtarzać);
- `--extra CZĘSTOTLIWOŚĆ:WZMOCNIENIE:Q`: dodatkowe pasmo typu peaking (20–20000 Hz, −12…+6 dB, Q 0.3–10).
  Można je powtórzyć: do 2 razy w presecie do zapisania, do 6 razy przy `live`.

Suwaki przyjmują całe dB od −10 do +10, tak jak w aplikacji. Wartości w poleceniach, także Q,
podajesz z kropką (3.5).

### Pełny tryb parametryczny: do 11 własnych pasm

Słuchawki nic nie wiedzą o suwakach, odtwarzają po prostu listę filtrów. Z opcją `--band`
zamiast `--base-slot` albo `--sliders` preset składa się wyłącznie z Twoich pasm, a aplikacja
pokazuje wszystkie suwaki na 0:

```sh
python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF moj-peq \
    --band low_shelf:80:4:0.7 --band peaking:2800:-2:2 --band peaking:6250:-3:3 \
    --band high_shelf:10000:-2:0.8
python3 -m a1000eq live AA:BB:CC:DD:EE:FF --preset moj-peq      # najpierw posłuchaj
python3 -m a1000eq write AA:BB:CC:DD:EE:FF --slot 2 --preset moj-peq --select
```

`--band TYP:CZĘSTOTLIWOŚĆ:WZMOCNIENIE:Q` można powtarzać. TYP to `peaking`, `low_shelf`
albo `high_shelf`; częstotliwość 20–20000 Hz, wzmocnienie −12…+10 dB, Q 0.3–10. Nie łączy się
z `--set` ani `--extra`. Jeśli pasm jest mniej niż 10, narzędzie dopełnia je pasmami 0 dB,
które nie zmieniają dźwięku. Przy półkach Q około 0,7 daje łagodne zbocze, a wyższe Q dodaje garb przy
częstotliwości granicznej. Wszystkie trzy typy filtrów zgadzają się co do bajtu z biblioteką aplikacji, od 1 do 15 pasm.

**Ile pasm.** Firmware przyjmuje do 15 pasm (zmierzone na EAH-AZ100, patrz Stan), ale przy odczycie slotu słuchawki zwracają
najwyżej 1000 bajtów. Rekord 11 pasm ma 924 bajty, a 12 pasm miałby 1004. Dlatego narzędzie
zapisuje najwyżej 11 pasm: wszystko, co zapisze, odczytuje z powrotem i porównuje co do bajtu,
a kopia zapasowa ma sens tylko wtedy, gdy jest kompletna. Presety z 12–15 pasmami działają
przez `live`, które gra je do zmiany presetu albo wyłączenia słuchawek; `write` ich odmawia.

**Duże podbicia i głębokie cięcia.** Procesor liczy na liczbach stałoprzecinkowych, więc
biblioteka PEQ aplikacji pilnuje, żeby sygnał w każdym filtrze mieścił się w zakresie. Jeśli
łączna krzywa EQ ma szczyt powyżej +12 dB, biblioteka obniża poziom na początku łańcucha
i podnosi go o tyle samo na końcu, ale najwyżej o 6 dB: powyżej około +18 dB preset gra ciszej,
niż wynika z jego krzywej. Jeśli przez głębokie cięcie dotychczasowa część
łańcucha przekroczyłaby ten sam poziom, biblioteka zapisuje ten filtr inaczej. Do +18 dB
brzmienie się nie zmienia, zmieniają się tylko zapisane liczby. Same suwaki aplikacji dochodzą
najwyżej do około +11,6 dB, więc w aplikacji chodzi głównie o głębokie cięcia; z dodatkowym pasmem
albo z własnymi pasmami możliwe jest jedno i drugie. Narzędzie odtwarza oba zachowania. Odmawia w dwóch
rzadkich przypadkach. Pierwszy to cięcie tuż przy progu, gdy nie da się ustalić, którą drogę
wybierze biblioteka: wystarczy zmienić suwak o 1 dB albo dodatkowe lub własne pasmo o 0,1 dB.
Drugi to własne pasma, które w jednym miejscu sumują tyle podbić, że łączne wzmocnienie nie
mieści się w formacie liczb słuchawek.

Współczynniki liczy generator wbudowany w narzędzie (`a1000eq/peq.py`, czysty Python). Powstał
przez porównywanie danych wejściowych i wyników biblioteki PEQ z aplikacji Technics i odtwarza
co do bajtu każdy rekord wzorcowy, także w obu opisanych wyżej przypadkach. Zanim `make-preset`
zaufa generatorowi, generuje od nowa współczynniki każdego oryginalnego slotu z Twojej kopii.
Jeśli choć jeden nie zgadza się **co do bajtu** z tym, co zapisały słuchawki, niczego nie tworzy.

## Wskazówki

- **Posłuchaj przed zapisem.** `live` włącza preset tymczasowo, do przełączenia presetu albo
  wyłączenia słuchawek, i niczego nie zapisuje.
- **Porównuj dwie wersje.** Wgraj je do Custom 1 i Custom 2 i przełączaj przez `select` albo w
  aplikacji. Małe różnice, na przykład 1 dB przy 12 kHz, łatwiej ocenić, przełączając wersje
  jedna po drugiej.
- **Dodatkowe pasmo wykorzystaj tam, gdzie suwaki nie sięgają:** do wąskiego cięcia między dwoma
  suwakami albo cięcia węższego niż suwak. Im wyższe Q, tym węższe pasmo: Q 3 to około pół
  oktawy, Q 1 około 1,4 oktawy. Cięcia są bezpieczniejsze niż podbicia.
- **Przykład jednego słuchacza:** suwaki 110 +2, 250 0, 500 +1, 1k +2, 2.5k −3, 4k +2, 8k 0,
  12k −6 oraz 6250 Hz −3 dB Q 3, żeby złagodzić ostry hi-hat. Gusta są różne, więc traktuj to
  jako punkt wyjścia:
  `python3 -m a1000eq make-preset AA:BB:CC:DD:EE:FF przyklad --sliders "2 0 1 2 -3 2 0 -6" --extra 6250:-3:3`
- Przed każdą sesją na Macu wyłącz Bluetooth w telefonie. Po skończeniu połącz telefon ponownie,
  a aplikacja pokaże presety jak wcześniej.

## Warto wiedzieć

- **W aplikacji tylko przełączaj presety.** Ruszenie suwaka sprawia, że aplikacja zapisuje slot od
  nowa ze swoich 9 pasm, a dodatkowe pasmo (albo wszystkie własne pasma) znika. Gdy aplikacja zapyta, czy zapisać zmiany,
  odpowiedz, że nie. `check` pokaże, czy w slocie jest nadal to, co zapisało narzędzie.
- `write` nadpisuje tylko slot, w którym jest oryginał albo to, co narzędzie zapisało ostatnio.
  Jeśli slot zmieniła aplikacja, najpierw uruchom `restore`.
- **Głośność:** podbicie pasma podnosi poziom dźwięku. Po wgraniu nowego presetu zacznij od cichszego słuchania.
- Kopie, presety i zapis tego, co trafiło do słuchawek, leżą w
  `~/Library/Application Support/a1000-eq/`, osobno dla każdego adresu słuchawek. Preset da się
  zapisać tylko w słuchawkach, dla których powstał, bo tylko na nich przeszedł samotest. `restore`
  przywraca pierwszą czystą kopię danego slotu, więc jej nie usuwaj.

## Testy

```sh
python3 -m unittest discover -s tests
```

Testy działają bez słuchawek, na symulowanym urządzeniu (`tests/fake_bridge.py`). Sprawdzają
listę dozwolonych operacji, kopie zapasowe, blokadę firmware, zapis, przywracanie, przełączanie
presetów, samotest generatora oraz zgodność generatora z wynikami wzorcowymi z biblioteki aplikacji.

## Podziękowania

- **[feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev)**: inżynieria wsteczna, na
  której opiera się to narzędzie. Autor tego projektu rozpracował polecenia RACE, klucze i formaty
  slotów EQ oraz układ pasm w aplikacji. Jego generator PEQ posłużył jako wzorzec, z którym
  porównano wbudowany generator. To repozytorium jest niezależną implementacją i nie zawiera kodu
  z tamtego projektu. Fakty o protokole, na których się opiera (numery poleceń, układ rekordów,
  limit 15 pasm i 1000 bajtów odczytu), pochodzą z jego dokumentacji.

## Licencja

MIT, zobacz [LICENSE](LICENSE).
