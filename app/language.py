"""What Panna knows about words: the same word in Hindi, English and Hinglish, and how words sound."""
import functools
import re
import unicodedata
from pathlib import Path

HINDI = re.compile(r"[\u0900-\u097f]")

# Question words, and how to ask the same thing in the other language: words | English start | Hindi end.
ASK = [(set(words.split()), en, hi) for words, en, hi in (row.split("|") for row in """
kitna kitni ketna ketni कितना कितनी|how much is the|कितना है
kitne कितने|how many|कितने हैं
kab kb when कब|when is the|कब है
kahan kaha kha where कहाँ कहां|where is the|कहाँ है
kisko kise whom किसको किसे|who gets the|किसको मिलता है
kaun kon kisne who कौन किसने|who|कौन है
kaunsa kaunsi kaunse konsa konsi konse which कौनसा कौनसी कौनसे|which|कौन सा है
kaise kese कैसे|how to|कैसे
kyun kyu kyon why क्यों|why|क्यों""".strip().splitlines())]
CAN = set("can sakta sakte sakti sakenge sakunga sakungi sakoge skta skte skti सकता सकते सकती सकेंगे".split())
YES_NO = set("kya क्या is are does do".split())
# Little words that show a question is Hindi typed in English letters.
_MARKERS = set("""kya kaun kon kaunsa konsa kab kahan kaha kyun kyu kaise kitna kitni kitne hai hain hoga hogi hota hoti sakta sakte sakti chahiye
milega milegi milta lagega lagegi lagta ka ki ke ko se mein liye aur ya nahi nahin nhi bina baad pehle tak saath
milenge milengi milte milti lagenge honge hongi hote krna krne karna karne kese kb kha ketna ketni skta skte skti sakunga sakungi chahie chaiye
mujhe muje mera mere meri hume batao btao bataye bataiye btaiye diya liya wala wale wali""".split())
# Words that say nothing about the topic of a question.
STOP = set("""a an the is are was be been am being of to in on for and or as but if so than then what when where who whom which why how do does did done can could may might must
i my me we our us you your it its this that these those there here he she his her him they them their with from at by about any per not no yes please will would shall should have has had having get got give given gives
tell say said says explain describe number much many long happen happens kind type way want need needed see find show make made take taken use used using go going come keep kept let put required available possible also only just more most some all each every other another same during between under over facility facilities detail details information info
है हैं हूँ हो था थे थी का की के को से में पर और या क्या कब कहाँ कहां कौन कौनसा कौनसे कौनसी सा सी कितना कितनी कितने कैसे कैसा क्यों किस किसने किसका किसे यह वह ये वे इस उस इसका उसका इसे उसे लिए तो भी ही नहीं होगा होगी होंगे होता होती होते होने हुआ हुई
एक सकते सकता सकती कर करें करना करने करता करते दे दें देना देने देता देते ले लें लेना लेने जा जाए जाना जाने जाता जाती जाते आ आना आने रख रखना रखने मिलेगा मिलेगी मिलेंगे मिलता मिलती मिलना लगेगा लगेगी लगेंगे लगता लगती लगते साथ चाहिए बताओ बताइए जरूरी सुविधा सुविधाएं सुविधाएँ जानकारी
aa ja jana jane jaana jaane aana aane kar karna karne karni karta karte karke batao bata do dena dene dete deta lena lene leta lete raha rahi rahe milti milte milna hone hona ho rakhna rakhne sakenge banega banegi banenge banana chahte zaroori jaruri kis kisne kisko kitna wala wale wali todne todna tootne suvidha suvidhaye jankari jaankari
rehne rahne rehna rahna reh rah rehta rehte rehti rahega rahegi rahenge jaye jaaye jayega jaayega jayegi jaayegi jaenge honi hua hui hue padta padti padega padegi padenge gaya gayi gaye kiya kiye karu karun kare karen
kiska kiski kiske jo jis jab tab agar toh bhi hi sab sabhi koi kuch mujhe mera mere meri hum hume hamein humein aap aapka apna apne apni yahan yaha wahan waha ye yeh wo woh us uska iska banata banati banate deti par me
किसकी किसके जो जिस जब तब अगर सब सभी कोई कुछ मुझे मेरा मेरे मेरी हम हमें आप आपका अपना अपने अपनी यहाँ यहां वहाँ वहां रहना रहने रहता रहते रहती रहेगा रहेगी पड़ता पड़ती पड़ेगा पड़ेगी गया गई गए किया किए जाएगा जाएगी जाएंगे कहा वाला वाली वाले
gets into out up down off through else someone anyone please plz pls kindly sir madam
le la hu hun hoon milenge milengi mil mila mili mile lagenge lagti lagte laga lagi lage honge hongi hote chalega chalegi chalenge karega karegi karenge karunga karungi krna krne krni kr kru kre krte krta krenge
dega degi denge diya diye di dijiye dijiyega lega legi lenge liya lijiye jayenge jaega jaaega jata jati jate aayega aayegi aayenge aega aata aati aate aaya aayi aaye rakhe rakhein rakh rakha rakhi
chahie chaiye chahiyen nhi muje mujhko hamko humko aapko apko apka unko usko isko inko kesa kaisa kaisi bataye bataiye batayein bataen btao btaiye ji bhai vala vali vale mai main pe yadi matlab ham sath bare baare
gya gyi gye ga gi ge kuchh abhi phir lekin magar yani thoda jyada zyada kam bahut bohot
मिलते मिल मिला बताएं बताइये बतायें कृपया करेंगे करेगा करेगी करूँ करूं कीजिए दिया दिए दी देंगे देगा लिया लेंगे जायेगा आएगा आएगी आएंगे रखें बारे यदि बाद पहले बिना तक ज्यादा कम बहुत रहा रही रहे""".split()) | _MARKERS | CAN | YES_NO | {w for ask in ASK for w in ask[0]}
STOP = {w.replace("\u093c", "") for w in STOP}
# A question about one of these is often answered by a line about the other: "only for boys", "not permitted".
RELATED = [("girl", "boy"), ("allowed", "banned"), ("open", "close"), ("photo", "camera"), ("deposit", "payment"), ("ill", "medical")]
# Endings of plurals and the like, and what the dictionary form has instead: कमरों -> कमरा, kitabein -> kitab.
ENDINGS = [("ियों", "ी"), ("ियां", "ी"), ("ियाँ", "ी"), ("ाओं", "ा"), ("ाएं", "ा"), ("ाएँ", "ा"), ("ों", ""), ("ों", "ा"), ("ें", ""), ("े", "ा"),
           ("iyon", "i"), ("iyan", "i"), ("iyaan", "i"), ("iya", "i"), ("ein", ""), ("en", ""), ("on", ""), ("on", "a"), ("e", "a")]
# Two words that mean one thing together.
MONEY_BACK = re.compile(r"\b(?:money|amount|pais[ae]|पैस[ाे]|राशि)\s+(?:back|wapas|vapas|wapis|vapis|वापस)(?!\w)", re.I)
DEGREES = set("bcom bsc ba bca bba btech bed llb mcom msc ma mca mba mtech phd diploma".split())


def _plain(word: str) -> str:
    """Without the dot under some Hindi letters: फ़ीस and फीस are the same word."""
    return word.replace("\u093c", "")


def _hindi(word: str) -> bool:
    return "\u0900" <= word[0] <= "\u097f"


# ---- how words sound ----
_SOUNDS = str.maketrans({**dict(zip("कखगघचछजझटठडढणतथदधनपफबभमरलळशषसज़", "kkggccjjttddnttddnpfbbmrllsssj")), **dict(zip("cqz", "kkj")), "x": "ks", "ं": "n", "ँ": "n"})
_VOWELS = str.maketrans({**dict.fromkeys("िीइई", "i"), **dict.fromkeys("ुूउऊ", "u"), **dict.fromkeys("ेैएऐ", "e"), **dict.fromkeys("ोौॉओऔऑ", "o"), "ह": "h", "व": "v", "य": "y", "ृ": "ri"})


def _spoken(word: str) -> str:
    """One letter for each sound, in either script. The sound a is left out, since Hindi often does not write it."""
    word = _plain(word).replace("sch", "sk").replace("ch", "\0").replace("ck", "k").replace("ph", "f").replace("क्ष", "कश").replace("ज्ञ", "ग").replace("tion", "sn")
    return re.sub("c(?=[eiy])", "s", word)


@functools.lru_cache(maxsize=50_000)
def _sound(word: str) -> str:
    """Consonants only, so that Jaipur and जयपुर, or ticket and टिकट, come out the same."""
    code = "".join(c for c in _spoken(word).translate(_SOUNDS).replace("\0", "c") if c in "kgcjtdnpfbmrls")
    return re.sub(r"(.)\1+", r"\1", code).replace("nm", "m").replace("np", "mp").replace("nb", "mb")


@functools.lru_cache(maxsize=50_000)
def _say(word: str) -> str:
    """With the vowels too, for short words: gaadi is गाड़ी and not गद्दा."""
    word = _spoken(word)
    for typed, sound in (("sh", "s"), ("th", "t"), ("dh", "d"), ("bh", "b"), ("gh", "g"), ("kh", "k"), ("jh", "j"), ("w", "v"), ("ee", "i"), ("oo", "u"), ("ai", "e"), ("ay", "e"), ("au", "o"), ("ou", "o")):
        word = word.replace(typed, sound)
    code = "".join(c for c in word.translate(_SOUNDS).translate(_VOWELS).replace("\0", "c") if c in "kgcjtdnpfbmrlshvyiueo")
    return re.sub(r"(.)\1+", r"\1", code)


# ---- letters said one by one: TV is टीवी, एटीएम is ATM ----
_LETTERS = dict(zip("abcdefghijklmnopqrstuvwxyz", "ए बी सी डी ई एफ जी एच आई जे के एल एम एन ओ पी क्यू आर एस टी यू वी डब्ल्यू एक्स वाई जेड".split()))
_NAMES = {name: letter for letter, name in _LETTERS.items()}
_NAME, _LAST = "|".join(_NAMES), "कॉम|एड|टेक|फिल|फार्मा"
_DOTTED = re.compile(rf"(?<![\u0900-\u097f])(?:(?:(?:{_NAME})+\.)+(?:(?:{_NAME})+|{_LAST})(?![\u0900-\u097f])|(?:{_NAME})\.(?:\s(?:{_NAME})\.)+)")


def _pieces(word: str) -> list[str]:
    """The letter names in a Hindi word: एटीएम gives ए, टी, एम. Empty if it is not made of them."""
    if word in _NAMES or word in _LAST.split("|"):
        return [word]
    for name in _NAMES:
        if word.startswith(name) and (rest := _pieces(word[len(name):])):
            return [name, *rest]
    return []


def _letters(word: str) -> str:
    """The same letters in the other script, or nothing if the word is not letters said one by one."""
    if _hindi(word):
        return "".join(_NAMES.get(p, "?") for p in parts) if len(parts := _pieces(word)) > 1 and parts[-1] in _NAMES else ""
    return "".join(_LETTERS[c] for c in word) if re.fullmatch("[a-z]{2,5}", word) else ""


def spaced(word: str) -> str:
    """How letters with dots are stored for word search: ए.सी. as "ए सी", B.Com as "b com"."""
    if _hindi(word):
        return " ".join(parts) if len(parts := _pieces(word)) > 1 else ""
    return {"phd": "ph d", "llb": "ll b", "diploma": ""}.get(word, f"{word[0]} {word[1:]}") if word in DEGREES else ""


# ---- the word list ----
_ROWS, _SMALL = (part.strip().splitlines() for part in re.sub(r"(?m)^#.*\n", "", (Path(__file__).parent / "words.txt").read_text("utf-8")).split("@small"))
SMALL = {typed: line.split()[0].replace("-", " ") for line in _SMALL if line.strip() for typed in line.split()[1:]}
_GROUP: dict[str, set[str]] = {}
_EN: dict[str, str] = {}
_HI: dict[str, str] = {}
for _row in _ROWS:
    if _row.count("|") != 2:
        continue
    _en, _hi, _typed = (part.split() for part in _row.split("|"))
    for _w in {*_en, *_hi, *_typed}:
        _GROUP.setdefault(_plain(_w), set()).update(_en, _hi, _typed)
        _EN.setdefault(_plain(_w), _w if _w in _en else _en[0])
        _HI.setdefault(_plain(_w), next((h for same in (_say, _sound) for h in _hi if same(h) == same(_w) != ""), _hi[0]))  # chutti is छुट्टी rather than अवकाश


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text.lower()).replace("\u200d", "").replace("\u200c", "")
    text = re.sub(r"(?<=\b[a-z])\.(?=[a-z])", "", text)  # b.com -> bcom, b.sc -> bsc
    if "." in text:
        text = _DOTTED.sub(lambda m: re.sub(r"[.\s]", "", m[0]), text)  # टी.वी. -> टीवी
    return re.findall(r"[^\W_][\w\u0900-\u0963\u0966-\u097f]*", text)


def _base(word: str) -> str:
    """The form of a word that the table above knows, if there is one."""
    word = _plain(word)
    if word not in _GROUP:
        for end, instead in ENDINGS:
            known = word[:-len(end)] + instead
            if word.endswith(end) and len(known) >= (3 if _hindi(word) else 4) and known in _GROUP:
                return known
    return word


def is_hinglish(q: str) -> bool:
    w = words(q)
    return not HINDI.search(q) and sum(x in _MARKERS for x in w) >= (1 if len(w) <= 4 else 2)


def _start(q: str, w: list[str]) -> tuple[str, str]:
    """How to ask it: the English start and the Hindi end."""
    much = re.search(r"\bhow (much|many)\b", q.lower())
    if much:
        return ASK[much[1] == "many"][1:]
    for asks, en, hi in ASK:
        if not asks.isdisjoint(w):
            return en, hi
    if not CAN.isdisjoint(w):
        return "can I", "सकते हैं क्या"
    if w and (w[0] in YES_NO or w[-1] in YES_NO):
        return "is there", "है क्या"
    return "what is the", "क्या है"


def _joined(q: str) -> str:
    """wi-fi as wifi and e-mail as email, the way the word list has them."""
    return re.sub(r"(\w+)-(\w+)", lambda m: m[1] + m[2] if m[1] + m[2] in _GROUP else m[0], q.lower())


def _topic(q: str) -> list[str]:
    """The words that carry the question."""
    topic = [w for w in dict.fromkeys(words(MONEY_BACK.sub("refund", _joined(q)))) if _plain(w) not in STOP and (len(w) > 1 or w.isdigit())]
    groups = [_GROUP.get(_base(w), {w}) for w in topic]
    if any("book" in g for g in groups) and any("fine" in g for g in groups):  # returning a library book is not a refund
        topic = [w for w, g in zip(topic, groups) if "refund" not in g or "refund" in w]
    return topic


def _key_words(q: str) -> list[set[str]]:
    """The same words, each with its other spellings and languages."""
    return [_GROUP.get(_base(w), {w, _plain(w), _letters(w)} - {""}) for w in _topic(q)]


def variants(q: str) -> list[str]:
    """The question as typed, in English and in Hindi. Word-by-word translation is rough, but it lets
    a Hindi or Hinglish question match an English PDF, and the other way round. Typed Hindi keeps its
    word order, so it becomes a proper Hindi sentence."""
    if not words(q):
        return [q, q, q]
    en, hi = _start(q, words(q))
    topic = _topic(q)
    hindi, typed = bool(HINDI.search(q)), is_hinglish(q)
    return [q, q if not hindi and not typed else f"{en} {' '.join(_EN.get(_base(x), x) for x in topic)}?",
            q if hindi else f"{' '.join(SMALL.get(w) or _HI.get(_base(w), w) for w in words(_joined(q)))}?" if typed else f"{' '.join(_HI.get(_base(x), x) for x in topic)} {hi}?"]
