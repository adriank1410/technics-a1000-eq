# technics-a1000-eq

*[English version: README.md](README.md)*

Proste narzędzie wiersza poleceń na macOS do własnych presetów EQ w słuchawkach **Technics EAH-A1000**.

Aplikacja Technics Audio Connect daje 8 suwaków na stałych częstotliwościach. Pod spodem
słuchawki mają korektor parametryczny i przyjmują o jedno pasmo więcej, niż aplikacja potrafi
pokazać. To narzędzie pozwala je dodać, na przykład wąskie cięcie w miejscu, do którego nie
sięga żaden suwak. Presety nadal przełączasz w aplikacji.

Co potrafi:

- odczytać firmware, baterię i wszystkie trzy sloty Custom oraz zachować ich kopię (tylko odczyt);
- przygotować preset z Twoich suwaków i jednego dodatkowego pasma;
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

## Jak to działa

Narzędzie otwiera kanał szeregowy słuchawek (RFCOMM) przez mały pomocniczy program w Swifcie
(`bridge/`). Rozmawia z nimi protokołem Airoha RACE, tym samym co aplikacja. Każdy slot Custom
to w pamięci ustawień dwa rekordy:

- **współczynniki:** to, co faktycznie odtwarza procesor dźwięku: aplikacja zapisuje 9 pasm, to narzędzie 10;
- **rekord UI:** to, co wyświetla aplikacja; zawsze 9 pasm z aplikacji.

Narzędzie zapisuje 10-pasmowe współczynniki razem z 9-pasmowym rekordem UI w formacie
aplikacji, dzięki czemu aplikacja działa dalej. Dodatkowego pasma po prostu w niej nie widać.

## Wymagania

- macOS z Xcode Command Line Tools (`xcode-select --install`), potrzebnymi do `swiftc`
- Python 3.9 lub nowszy (wystarczy systemowy `python3`)
- Tylko do `make-preset`:
  - klon [feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev), w którym są generator PEQ i używana przez niego biblioteka PEQ;
  - Python 3.12 z `unicorn==2.1.4`, `pyelftools` i `capstone`.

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

Do `make-preset`:

```sh
git clone https://github.com/feiudfyg/technics-rev.git ../technics-rev
python3.12 -m venv .venv
.venv/bin/pip install 'unicorn==2.1.4' pyelftools capstone
```

## Użycie

W przykładach jest adres `AA:BB:CC:DD:EE:FF`. Wpisz w to miejsce adres swoich słuchawek.

```sh
# 1. Odczytaj wszystko i zachowaj kopię (nic nie zapisuje). Zacznij od tego.
python3 -m a1000eq probe AA:BB:CC:DD:EE:FF

# 2. Przygotuj preset: suwaki z oryginalnego Custom 3 (z pierwszej kopii), 8k na 0
#    i dodatkowe cięcie przy 6250 Hz, -3 dB, Q 3.
.venv/bin/python -m a1000eq make-preset AA:BB:CC:DD:EE:FF moje-ciecie \
    --base-slot 3 --set 8k=0 --extra 6250:-3:3 --technics-rev ../technics-rev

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

- `--base-slot N` albo `--sliders "2 0 1 2 -3 2 0 -7"` (jedno z nich jest wymagane): suwaki z oryginalnego Custom N albo wszystkie 8 suwaków podane ręcznie, w kolejności 110, 250, 500, 1k, 2.5k, 4k, 8k, 12k;
- `--set 12k=-6`: zmiana jednego suwaka (można powtarzać);
- `--extra CZĘSTOTLIWOŚĆ:WZMOCNIENIE:Q`: jedno dodatkowe pasmo typu peaking (20–20000 Hz, −12…+6 dB, Q 0.3–10).

Suwaki przyjmują całe dB od −10 do +10, tak jak w aplikacji. Opcje zaawansowane:
`--gen-python` (Python z unicorn, pyelftools i capstone; domyślnie ten, który uruchamia
narzędzie), `--lib` (inna kopia biblioteki PEQ) i `--allow-other-lib` (zgoda na bibliotekę
o innej sumie kontrolnej; samotest co do bajtu nadal obowiązuje). `make-preset` uruchamiaj
przez `.venv/bin/python`, jak wyżej, albo systemowym `python3` z opcją `--gen-python .venv/bin/python`.

Zanim `make-preset` zaufa generatorowi, generuje od nowa współczynniki każdego oryginalnego slotu
z Twojej kopii. Jeśli choć
jeden nie zgadza się **co do bajtu** z tym, co zapisały słuchawki, niczego nie tworzy. Narzędzie
przyjmuje tylko znaną wersję biblioteki PEQ, tę z technics-rev, i sprawdza ją po skrócie SHA-256.

## Warto wiedzieć

- **W aplikacji tylko przełączaj presety.** Ruszenie suwaka sprawia, że aplikacja zapisuje slot od
  nowa ze swoich 9 pasm, a dodatkowe pasmo znika. Gdy aplikacja zapyta, czy zapisać zmiany,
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
presetów i samotest generatora.

## Podziękowania

- **[feiudfyg/technics-rev](https://github.com/feiudfyg/technics-rev)**: inżynieria wsteczna, na
  której opiera się to narzędzie. Autor tego projektu rozpracował polecenia RACE, klucze i formaty
  slotów EQ, układ pasm w aplikacji oraz przygotował generator PEQ uruchamiany przez `make-preset`. To
  repozytorium zawiera niezależną implementację i nie zawiera kodu z tamtego projektu.

## Licencja

Kod w tym repozytorium jest na licencji MIT, zobacz [LICENSE](LICENSE). Nie obejmuje ona
technics-rev ani biblioteki PEQ, które mają własne warunki.
