"""The word lists that decide what the inventory may show, and what is shown.

The lists are checked against a list of names (first names, surnames, places, brands and device names), also
for every two words written together and for every three short words: a name built out of generic words by
case splitting (``ToBy``, ``BestPool``) must not come out of them. And whatever the inventory shows of a CSV
header or a JSON key is read back here by a second, separate tokenizer and must be made of generic words only.
"""

from __future__ import annotations

import io
import itertools
import json
import random
import re

import pytest
from inventory_fixtures import Described

from trailden_engine.inventory import csvscan, jsonscan
from trailden_engine.inventory.masking import PHRASES, VOCABULARY, is_known_word, mask_component
from trailden_engine.inventory.vocabulary import (
    COLUMN_STRONG,
    COLUMN_WEAK,
    KEY_STRONG,
    KEY_WEAK,
    MAX_KEY_CHARS,
    WEAK_PAIRS,
    _is_generic_short_key,
    is_generic_cell,
    is_generic_key,
    is_list_key,
)

# First names, surnames, places, brands, devices: made-up and common ones. None of them may be a generic word.
_NAMES = """
james john robert michael william david richard joseph thomas charles chris christopher daniel matthew anthony
mark donald steven paul andrew joshua kenneth kevin brian george timothy ronald edward jason jeffrey ryan
jacob
gary nicholas eric jonathan stephen larry justin scott brandon benjamin samuel gregory frank alexander raymond
patrick jack dennis jerry tyler aaron jose adam henry nathan douglas zachary peter kyle walter ethan jeremy
harold keith christian roger noah gerald carl terry sean austin arthur lawrence jesse dylan bryan joe jordan
billy bruce albert willie gabriel logan alan juan wayne roy ralph randy eugene vincent russell elijah louis
bobby philip johnny max toby tom tim tony sam ben dan jim jon luke finn jake ian ivan oscar leo felix hugo
otto theo alex noel ray rick rob ron ross rex rod sid ted wes will mary patricia jennifer linda elizabeth
barbara susan jessica sarah karen lisa nancy betty margaret sandra ashley kimberly emily donna michelle carol
amanda dorothy melissa deborah stephanie rebecca sharon laura cynthia kathleen amy angela shirley anna brenda
pamela emma nicole helen samantha katherine christine debra rachel carolyn janet catherine maria heather diane
olivia julie joyce victoria ruth virginia lauren kelly christina joan evelyn judith megan andrea cheryl hannah
jacqueline martha gloria teresa ann sara madison frances kathryn janice jean abigail alice julia judy sophia
grace denise amber doris marilyn danielle beverly isabella theresa diana natalie brittany charlotte marie
kayla alexis lori rose ada eva ida ina ona ora asa mia lea lena nora mila lucy lily ella zoe ivy eve april may
june dawn hope faith joy summer autumn iris ruby pearl violet jade sky rain river eden mia ali ola ana
hans karl franz fritz heinz horst jens jan lars sven uwe wolfgang dieter gerhard helmut manfred werner ulrich
anke ute petra sabine monika renate karin gisela brigitte heike ingrid ursula birgit klaus juergen
krisztina zoltan laszlo gabor istvan janos balazs attila tamas csaba gergely bence mate levente
zsolt viktor miklos sandor jozsef ferenc imre bela gyula zsuzsa judit katalin erzsebet ilona agnes zsofia reka
dora fanni boglarka tunde edit gabriella timea szilvia
smith johnson williams brown jones garcia miller davis rodriguez martinez hernandez lopez gonzalez wilson
anderson taylor moore jackson martin lee perez thompson white harris sanchez clark ramirez lewis robinson
walker young allen king wright torres nguyen hill flores green adams nelson baker hall rivera campbell
mitchell
carter roberts gomez phillips evans turner diaz parker cruz edwards collins reyes stewart morris morales
murphy
cook rogers gutierrez ortiz morgan cooper peterson bailey reed howard ramos cox ward richardson watson brooks
chavez wood bennett gray mendoza ruiz hughes price alvarez castillo sanders patel myers long foster jimenez
powell jenkins perry sullivan bell coleman butler henderson barnes fisher vasquez simmons romero patterson
hamilton graham reynolds griffin wallace moreno west cole hayes bryant herrera gibson ellis tran medina
aguilar stevens murray ford castro marshall owens harrison fernandez mcdonald woods washington kennedy wells
vargas chen freeman webb tucker guzman burns crawford olson simpson porter hunter gordon mendez silva shaw
snyder mason dixon munoz hunt hicks holmes palmer wagner black robertson boyd stone salazar fox warren mills
meyer rice schmidt garza daniels ferguson nichols stephens soto weaver gardner payne grant dunn spencer
hawkins arnold pierce hansen peters santos hart bradley knight elliott cunningham duncan armstrong hudson
carroll lane riley andrews alvarado delgado berry perkins hoffman johnston matthews pena richards contreras
willis carpenter sandoval guerrero chapman rios estrada ortega watkins greene nunez wheeler valdez harper
burke larson santiago maldonado morrison franklin carlson dominguez carr lawson jacobs lynch singh vega
bishop montgomery oliver jensen harvey williamson gilbert dean sims espinoza howell wong reid hanson mccoy
garrett burton fuller wang weber welch rojas lucas marquez fields park yang little banks padilla day walsh
bowman schultz luna fowler mejia davidson acosta brewer holland juarez newman pearson curtis cortez
schneider barrett navarro figueroa keller avila wade molina stanley hopkins campos barnett bates chambers
caldwell beck lambert miranda byrd craig ayala lowe frazier powers neal leonard carrillo sutton fleming
rhodes shelton schwartz norris jennings watts duran walters cohen mcdaniel moran parks steele vaughn becker
holt barker terrell hale hail benson haynes horne best post pool block star race mass bone walk fat new old
mueller fischer schulz hoffmann koch bauer richter klein wolf schroeder neumann schwarz zimmermann braun
krueger hofmann hartmann lange schmitt krause meier lehmann schmid schulze maier koehler herrmann koenig
mayer huber kaiser fuchs lang scholz moeller weiss jung hahn schubert vogel friedrich guenther berger winkler
roth lorenz baumann franke albrecht schuster ludwig boehm winter kraus schumacher kraemer vogt jaeger sommer
gross seidel heinrich brandt haas schreiber graf schulte dietrich ziegler kuhn kuehn pohl engel horn busch
bergmann voigt sauer wolff pfeiffer
nagy kovacs toth szabo horvath varga kiss molnar nemeth farkas balogh papp takacs juhasz lakatos meszaros
olah racz fekete szilagyi torok feher gal kis szucs kocsis pinter fodor orsos szalai sipos magyar lukacs
gulyas biro
london paris berlin hamburg munich vienna wien budapest prague rome madrid lisbon dublin oslo stockholm
helsinki zurich geneva bern bonn essen koeln cologne dresden leipzig bremen hanover kassel ulm mainz trier
aachen jena split york hull bath reading derby ely ayr troy nice mesa orange tulsa salem boston dallas
denver phoenix chicago houston seattle miami portland sydney perth cairns darwin hobart auckland dunedin
toronto ottawa quebec montreal calgary vancouver alberta texas florida georgia carolina dakota nevada utah
ohio iowa maine kent essex devon dorset surrey sussex norfolk suffolk cumbria lancashire cheshire alps tyrol
bavaria saxony hesse wales scotland ireland england france spain italy poland sweden norway finland denmark
holland sandy rock bay lake field forest
garmin strava polar suunto wahoo coros fitbit apple samsung huawei xiaomi withings resmed edge fenix
forerunner vivoactive instinct enduro venu epix tacx zwift peloton cube trek giant canyon specialized
cannondale bianchi merida focus orbea cervelo pinarello colnago ridley bmc kona surly salsa shimano sram
campagnolo continental schwalbe michelin nike adidas puma asics saucony hoka mizuno salomon mammut ortlieb
vaude rapha castelli assos meta delta
ride list friend legend weeks
cadence cloud key keys parent rule sessions days
destiny journey harmony honor chance bliss cherish serenity unity trinity legacy liberty justice miracle
precious sunny dusty lucky rusty misty rocky windy hazel olive ginger pepper basil sage rosemary jasmine daisy
lily
fields parks banks hills woods lanes rivers stones cooks bakers reeds wells brooks bells mills hunts holmes
dale glen brook creek ford drive way
""".split()  # noqa: SIM905
NAMES: frozenset[str] = frozenset(_NAMES)

STRONG_SETS = {"path": VOCABULARY, "column": COLUMN_STRONG, "key": KEY_STRONG}


@pytest.mark.parametrize("which", sorted(STRONG_SETS))
def test_no_name_is_a_strong_generic_word(which: str) -> None:
    hits = sorted(NAMES & STRONG_SETS[which])
    assert hits == [], f"names in the {which} list: {hits}"


def test_the_lists_are_plain_lowercase_ascii_words_and_nested() -> None:
    for words in (*STRONG_SETS.values(), COLUMN_WEAK, KEY_WEAK):
        assert all(word.isascii() and word.isalpha() and word == word.lower() and len(word) >= 2
                   for word in words)
    assert VOCABULARY <= COLUMN_STRONG <= KEY_STRONG
    assert COLUMN_WEAK.isdisjoint(COLUMN_STRONG)
    assert KEY_WEAK.isdisjoint(KEY_STRONG)
    assert COLUMN_WEAK.isdisjoint(VOCABULARY)  # a path never shows a word that could be a name
    assert not {"max", "min", "di", "met", "pace", "power"} & VOCABULARY
    assert set(PHRASES) == {("di", "connect"), ("max", "met")}


def test_the_sizes_are_what_the_readme_says() -> None:
    """Pinned: a word added or taken out changes these numbers, and the README's table with them."""
    assert (len(VOCABULARY), len(COLUMN_STRONG), len(COLUMN_WEAK)) == (281, 384, 54)
    assert (len(KEY_STRONG), len(KEY_WEAK), len(WEAK_PAIRS)) == (438, 62, 21)


def _joined(words: list[str], size: int) -> set[str]:
    return {"".join(group) for group in itertools.product(words, repeat=size)}


def test_no_name_is_made_of_two_words_written_together() -> None:
    """``ToBy`` is Toby, ``AsA`` is Asa: a name built from generic pieces must not exist in any list."""
    for words in (VOCABULARY, KEY_STRONG | KEY_WEAK):
        listed = sorted(words)
        assert sorted(NAMES & _joined(listed, 2)) == []


def test_no_name_is_made_of_three_short_words_written_together() -> None:
    short = sorted(word for word in KEY_STRONG | KEY_WEAK if len(word) <= 4)
    assert len(short) > 50
    assert sorted(NAMES & _joined(short, 3)) == []


@pytest.mark.parametrize("name", ["Toby", "ToBy", "TOBY", "toBy", "Best Pool", "BestPool", "Day-Post", "Max",
                                  "Anna", "Zorbald Quixley"])
def test_such_a_name_is_masked_in_a_path_a_cell_and_a_key(name: str) -> None:
    assert is_generic_cell(name) is False
    assert is_generic_key(name.replace(" ", "").replace("-", "")) is False
    assert not any(piece for piece in re.findall(r"[A-Za-z]+", mask_component(f"{name}.csv"))
                   if piece.lower() == name.lower().replace(" ", "").replace("-", ""))


# ------------------------------------------------------------------ cells


@pytest.mark.parametrize(("cell", "generic"), [
    ("Activity ID", True), ("Elapsed Time", True), ("Max Heart Rate", True), ("Average Heart Rate", True),
    ("Pool Length", True), ("Elevation Low", True), ("Weighted Average Power", True), ("avgHR", True),
    ("Max Watts", True), ("Average Watts", True), ("Watts", False), ("Max Pace", True), ("Pace Max", False),
    ("Distance (km)", True), ("Relative Effort", True), ("From Upload", True),
    # a weak word alone, or next to another weak word, is not shown
    ("Max", False), ("Pace", False), ("Best Pool", False), ("Day Post", False), ("Low High", False),
    # not generic words, digits, other alphabets, look-alike letters, shapes of data
    ("Gewicht", False), ("Zorbald", False), ("Lap 2", False), ("219", False), ("a@b.example", False),
    ("https://example.test/x", False), ("\u2460", False), ("Dist\u212ance", False), ("\u212aeys", False),
    ("Elevation \u2155", False), ("", False), ("x" * 60, False), ("Max Heart Rate\n", True),
    ("Name\x00", False), ("Heart_Rate", True), ("heart/rate", True), ("Heart-Rate", True),
])
def test_what_a_header_cell_may_be(cell: str, generic: bool) -> None:
    assert is_generic_cell(cell) is generic


@pytest.mark.parametrize(("key", "generic"), [
    ("distance", True), ("avgHr", True), ("summarizedActivitiesExport", True), ("startTimeGmt", True),
    ("user_profile", True), ("activityId", True), ("maxHr", True), ("avg_hr", True), ("_private", True),
    ("max", False), ("pace", False), ("bestPool", False), ("day_post", False), ("maxMax", False),
    ("hr_219", False), ("Anna2", False), ("_15_07_31", False), ("vo2Max", False), ("zone1", False),
    ("Zorbald", False), ("Zorbaldq", False), ("2031-07-15", False), ("name!", False), ("a" * 41, False),
    ("k" * 40, False), ("", False), ("\u212aey", False), ("units\u212a", False), ("na\u00efve", False),
])
def test_what_a_json_key_may_be(key: str, generic: bool) -> None:
    assert is_generic_key(key) is generic


def test_a_key_is_never_longer_than_the_cap() -> None:
    assert is_generic_key("Distance" * 5) is True  # 40 characters
    assert is_generic_key("Distance" * 6) is False
    assert len("Distance" * 5) == MAX_KEY_CHARS


# ------------------------------------------------------------------ a second reader of what is shown

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")


def words_of(text: str) -> list[str]:
    """Another tokenizer than the inventory's: an upper-case run, or a capital and lower-case letters."""
    return [match.lower() for match in _WORD.findall(text)]


def assert_generic_text(text: str, strong: frozenset[str], weak: frozenset[str]) -> None:
    assert text.isascii(), text
    assert not any(character.isdigit() for character in text), text
    words = words_of(text)
    assert words, text
    assert "".join(re.findall(r"[A-Za-z]", text)).lower() == "".join(words), text
    for index, word in enumerate(words):
        assert word in strong or word in weak, (word, text)
        if word in weak:
            neighbours = words[max(index - 1, 0):index] + words[index + 1:index + 2]
            assert any(other in strong or (word, other) in WEAK_PAIRS or (other, word) in WEAK_PAIRS
                       for other in neighbours), (word, text)


# Column names recalled from the Strava and Garmin exports and the Withings table (from memory: the real files
# may differ, and the first real report will say). The point is that the common ones are not masked.
RECALLED_COLUMNS = """
Activity ID,Activity Date,Activity Name,Activity Type,Activity Description,Elapsed Time,Distance,
Max Heart Rate,Relative Effort,Commute,Activity Private Note,Activity Gear,Filename,Athlete Weight,
Bike Weight,Moving Time,
Max Speed,Average Speed,Elevation Gain,Elevation Loss,Elevation Low,Elevation High,Max Grade,Average Grade,
Average Positive Grade,Average Negative Grade,Max Cadence,Average Cadence,Average Heart Rate,Max Watts,
Average Watts,Calories,Max Temperature,Average Temperature,Total Work,Number of Runs,Uphill Time,
Downhill Time,
Other Time,Perceived Exertion,Type,Start Time,Weighted Average Power,Power Count,Prefer Perceived Exertion,
Perceived Relative Effort,Total Weight Lifted,From Upload,Grade Adjusted Distance,Weather Observation Time,
Weather Condition,Weather Temperature,Apparent Temperature,Dewpoint,Humidity,Weather Pressure,Wind Speed,
Wind Gust,Wind Bearing,Precipitation Intensity,Sunrise Time,Sunset Time,Moon Phase,Bike,Gear,
Precipitation Probability,Precipitation Type,Cloud Cover,Weather Visibility,UV Index,Weather Ozone,Jump Count,
Total Grit,Average Flow,Flagged,Average Elapsed Speed,Dirt Distance,Newly Explored Distance,
Newly Explored Dirt Distance,Activity Count,Total Steps,Carbon Saved,Pool Length,Training Load,Intensity,
Average Grade Adjusted Pace,Timer Time,Total Cycles,Recovery,Competition,Long Run,Media,
Activity Type,Date,Favorite,Title,Calories,Time,Avg HR,Max HR,Avg Cadence,Avg Pace,Best Pace,Total Ascent,
Total Descent,Avg Stride Length,Training Stress Score,Avg Power,Max Power,Total Strokes,Best Lap Time,
Number of Laps,Max Temp,Min Temp,Surface Interval,Decompression,Min Elevation,Max Elevation,Normalized Power,
Body Battery Drain,Avg Ground Contact Time,Avg Stroke Rate,
Weight,Fat mass,Muscle mass,Body Water,Bone mass,BMI,Systolic,Diastolic,Pulse,Sleep Score,Deep Sleep,
Light Sleep,
Awake,Resting Heart Rate,Steps,Floors,Intensity Minutes,Stress,Body Battery
""".replace("\n", "").split(",")


def test_the_columns_of_the_two_exports_that_we_know_of_are_not_masked() -> None:
    """All but three: a weak word alone is masked, also where it is a real column name (review 1-4, A2: Time
    is a bike brand, Media a place, Pulse a brand). Pinned, so that no other real name goes dark unnoticed."""
    masked = sorted({cell for cell in RECALLED_COLUMNS if not is_generic_cell(cell)})
    assert masked == ["Media", "Pulse", "Time"]


def test_a_real_header_of_those_columns_over_numbers_is_confirmed_and_shown() -> None:
    names = list(dict.fromkeys(RECALLED_COLUMNS))
    rows = "\n".join(",".join(str(row * 10 + column) for column in range(len(names))) for row in range(5))
    shape = csvscan.scan_csv(opener((",".join(names) + "\n" + rows + "\n").encode()))
    assert shape.header_confirmed
    shown = [cell for cell in shape.header if not cell.startswith("<")]
    assert shown == [name for name in names if name not in {"Media", "Pulse", "Time"}]


# ------------------------------------------------------------------ the reviewer's names (review 1-4, A2)

# Words of the lists that are, on their own, a brand, a device, a place, a country or state code, or a name
# (the reviewer's vocab_probe.py). None may be shown alone, in any case, as a cell, a key or a file name.
REVIEWED_WORDS = """
On Time Total Pulse Surface Ozone Carbon
Index Descent Swim Sensor
Media Sunrise Sunset Battery
HR ID IN ON KG KM PK UV
In Speed Body Daily Start Doc Sum Deco
""".split()  # noqa: SIM905 - a readable block of words, not code

# Names made of two or three list words that must not be shown either (brands, devices, the reviewer's
# names built from "in" and "on").
REVIEWED_PHRASES = ["On Running", "On Cloud", "Speed Sensor", "Cadence Sensor", "Bike Speed Sensor",
                    "Part On", "Set On", "The On", "All In", "Min In", "Max In", "Sub In", "Sum In",
                    "Long In", "Max Speed In", "Min Sub"]

# What still passes, and is said so in the README: a brand, gear or free text made of a weak word next to a
# strong one, or of strong words only. Pinned, so the README stays true.
STILL_SHOWN = ["Time Sport", "Time Bike", "Carbon Bike", "Dirt Bike", "Fat Bike", "Track Bike", "Commute",
               "Long Run", "Recovery Run", "Weight Loss", "Private Note", "Heart Rate Sensor",
               "Upload All Private User Data"]

# Real column and key names that must stay readable: weak words next to strong ones, and the fixed pairs.
STILL_READABLE_CELLS = ["Max Speed", "Wind Speed", "Start Time", "Sunrise Time", "Sunset Time", "UV Index",
                        "Max HR", "Avg HR", "Total Descent", "Total Ascent", "Body Battery",
                        "Body Battery Drain", "Activity ID", "Distance (km)", "Weight (kg)", "Elapsed Time",
                        "Average Speed", "Weather Ozone", "Surface Interval", "Total Steps", "Number of Runs",
                        "Avg Stroke Rate"]
STILL_READABLE_KEYS = ["heart_rate_id", "avgSpeed", "maxSpeed", "maxHr", "minHr", "avgHr", "startTimeGmt",
                       "startTimeLocal", "deviceId", "activityId", "userProfilePK", "differenceBodyBattery",
                       "sumDistance", "decoDive", "totalSteps", "summarizedActivitiesExport", "subSport",
                       "sub_sport"]


def _forms(word: str) -> list[str]:
    return [word, word.lower(), word.upper(), word.capitalize()]


def _key(text: str) -> str:
    words = text.split()
    return words[0].lower() + "".join(word.capitalize() for word in words[1:])


@pytest.mark.parametrize("word", REVIEWED_WORDS)
def test_a_reviewed_word_is_never_shown_alone(word: str) -> None:
    for form in _forms(word):
        assert not is_generic_cell(form), form
        assert not is_generic_key(form), form
        assert mask_component(f"{form}.csv") == "<word>.csv", form


@pytest.mark.parametrize("phrase", REVIEWED_PHRASES)
def test_a_reviewed_name_made_of_list_words_is_not_shown(phrase: str) -> None:
    for form in (phrase, phrase.replace(" ", "-"), phrase.replace(" ", "_"), phrase.replace(" ", "")):
        assert not is_generic_cell(form), form
        assert not is_generic_key(form.replace("-", "_")), form
    assert not is_generic_key(_key(phrase))
    name = phrase.replace(" ", "_") + ".csv"
    assert mask_component(name) != name


def test_in_and_on_are_in_no_list() -> None:
    """They spell names with the words next to them (Part_On, All-In, SumIn), and no column name needs
    them."""
    for words in (VOCABULARY, COLUMN_STRONG, COLUMN_WEAK, KEY_STRONG, KEY_WEAK):
        assert not {"in", "on"} & words


def test_no_reviewed_word_is_a_strong_word() -> None:
    reviewed = {word.lower() for word in REVIEWED_WORDS} - {"in", "on"}
    for which, words in STRONG_SETS.items():
        assert not reviewed & words, (which, sorted(reviewed & words))
    assert reviewed <= COLUMN_WEAK | KEY_WEAK
    assert all(len(word) != 2 for word in KEY_STRONG)  # a two-letter word can be a code or initials


@pytest.mark.parametrize("text", STILL_SHOWN)
def test_what_the_readme_says_still_passes_does(text: str) -> None:
    assert is_generic_cell(text)
    assert is_generic_key(_key(text))


def test_real_names_with_weak_words_stay_readable() -> None:
    assert [cell for cell in STILL_READABLE_CELLS if not is_generic_cell(cell)] == []
    assert [key for key in STILL_READABLE_KEYS if not is_generic_key(key)] == []


def test_a_lone_weak_key_is_a_list_word_and_does_not_mask_its_record() -> None:
    """``id`` alone is masked, but it is not a sign that the keys are data: the record keeps its field
    names."""
    assert is_list_key("id")
    assert not is_generic_key("id")
    shape = jsonscan.scan_json(opener(json.dumps({"id": 1, "distance": 2, "duration": 3}).encode()))
    assert set(shape.paths) == {"$", "$.<key>", "$.distance", "$.duration"}
    assert shape.maps_collapsed == 0
    codes = jsonscan.scan_json(opener(json.dumps({"countries": {"HR": 3, "ID": 9}}).encode()))
    assert not any("HR" in path or "ID" in path for path in codes.paths)


def test_a_first_row_mostly_of_lone_weak_words_is_not_a_header() -> None:
    """As before review 1-4, a first row needs 60 % of cells that would be shown: lone weak words do not
    count, so a row like this one shows nothing (on main, "Max,Pace,Best Pool,Distance" was not a header
    either)."""
    shape = csvscan.scan_csv(opener(b"Time,Pulse,Media,Index,Distance\n1,2,3,4,5\n6,7,8,9,10\n1,2,3,4,5\n"))
    assert not shape.header_confirmed
    assert shape.header_failed == ("few_generic_words",)
    assert not any(cell == "Distance" for cell in shape.header)


def test_what_passes_is_what_a_second_reader_finds_generic_in_thousands_of_random_texts() -> None:
    rng = random.Random(20310715)  # noqa: S311 - a fixed seed for a repeatable test
    pool = sorted(KEY_STRONG | KEY_WEAK) + sorted(NAMES)[:300] + ["a", "x", "2031", "219", "e", "ID", "HR"]
    separators = ["", "", " ", "_", "-", ".", "/", "(", ")", "'", "%", "\u212a", "\u2460", "\u00e9", "@", "1"]
    passed = 0
    for _ in range(30_000):
        pieces = []
        for _ in range(rng.randint(1, 4)):
            word = rng.choice(pool)
            pieces.append(rng.choice([word, word.capitalize(), word.upper()]))
        text = "".join(piece + rng.choice(separators) for piece in pieces).strip()
        if is_generic_cell(text):
            assert_generic_text(text.strip(), COLUMN_STRONG, COLUMN_WEAK)
            passed += 1
        if is_generic_key(text):
            assert_generic_text(text, KEY_STRONG, KEY_WEAK)
            passed += 1
    assert passed > 500  # the test really looked at generic texts, not only at refusals


def test_a_long_key_never_reaches_the_cache_that_keeps_its_arguments() -> None:
    before = _is_generic_short_key.cache_info().currsize
    for number in range(100):
        assert is_generic_key("Distance" * (6 + number)) is False
    assert _is_generic_short_key.cache_info().currsize == before


def opener(data: bytes):  # type: ignore[no-untyped-def]
    return lambda: io.BytesIO(data)


def test_a_header_row_of_vocabulary_words_that_is_really_data_shows_nothing_personal() -> None:
    """``Ride,Run,Walk`` over numbers: the first row may be data, but every word in it is generic."""
    shape = csvscan.scan_csv(opener(b"Ride,Run,Walk\n1,2,3\n4,5,6\n7,8,9\n"))
    for cell in shape.header:
        assert cell.startswith("<") or is_generic_cell(cell)
    shape = csvscan.scan_csv(opener(b"Distance,Elapsed Time,Heart Rate\n1,2,3\n4,5,6\n7,8,9\n"))
    assert shape.header_confirmed
    assert shape.header == ("Distance", "Elapsed Time", "Heart Rate")


def test_every_shown_cell_in_the_two_exports_is_a_generic_word(strava: Described, garmin: Described) -> None:
    shown = 0
    for described in (strava, garmin):
        for group in described.inventory.csv:
            for cell in group.header:
                if cell.startswith("<"):
                    assert re.fullmatch(r"<(?:cell (?:1-3|4-8|9-16|17-32|33\+) chars|empty)>", cell), cell
                else:
                    assert_generic_text(cell, COLUMN_STRONG, COLUMN_WEAK)
                    shown += 1
    assert shown > 10


def test_every_shown_key_in_the_two_exports_is_a_generic_word(strava: Described, garmin: Described) -> None:
    shown = 0
    for described in (strava, garmin):
        for group in described.inventory.json:
            for row in group.paths:
                for key in re.findall(r"\.([^.\[\]]+)", row.path):
                    if key == "<key>":
                        continue
                    assert_generic_text(key, KEY_STRONG, KEY_WEAK)
                    shown += 1
    assert shown > 10


def test_what_the_report_shows_is_cut_to_buckets_never_to_an_exact_length() -> None:
    texts = ["a", "ab", "abc", "abcd", "x" * 8, "x" * 9, "x" * 16, "x" * 17, "x" * 32, "x" * 33, "x" * 47]
    expected = ["1-3", "1-3", "1-3", "4-8", "4-8", "9-16", "9-16", "17-32", "17-32", "33+", "33+"]
    assert [csvscan.bucket(len(text)) for text in texts] == expected


def test_a_json_walk_that_is_stopped_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jsonscan, "MAX_NODES", 50)
    shape = jsonscan.scan_json(opener(json.dumps({"items": [{"distance": n} for n in range(100)]}).encode()))
    assert shape.truncated
    assert shape.nodes_capped
    assert is_known_word("activities")
    assert not is_known_word("Activit\u212aes")
