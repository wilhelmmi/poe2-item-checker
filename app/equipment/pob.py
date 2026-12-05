"""Offline import of a user-provided Path of Building 2 share-code snapshot."""

import base64
import binascii
import re
import xml.etree.ElementTree as ET
import zlib
from decimal import Decimal

from app.equipment.service import SLOT_CLASSES, parse_import_item
from app.parser.localization import canonical_item_class
from app.schemas.management import Slot

MAX_CODE_LENGTH = 800_000
MAX_XML_BYTES = 2_500_000
INVALID_CODE = "Ungültiger PoB2-Code. Bitte den Exportcode für Path of Building 2 einfügen."
NO_EQUIPMENT = "Das aktive PoB2-Set enthält keine eindeutig importierbaren Items."
_CODE_RE = re.compile(r"[A-Za-z0-9_+/\-]+={0,2}\Z")
_DECLARATION_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)
_TAG_RE = re.compile(r"^\{([^{}\r\n]+)\}\s*")
_LEVEL_RE = re.compile(r"LevelReq:\s*(\d+)\Z", re.I)
_IMPLICIT_RE = re.compile(r"Implicits:\s*(\d{1,4})\Z", re.I)
_CAPACITY_RE = re.compile(r"Charm Slots:\s*([1-3])\Z", re.I)
_CLASS_RE = re.compile(r"Item Class:\s*(.+)", re.I)
_RARITY_RE = re.compile(r"Rarity:\s*(Normal|Magic|Rare|Unique)\Z", re.I)
_UNROLLED_RE = re.compile(r"(?<![\d.])\(-?\d+(?:\.\d+)?--?\d+(?:\.\d+)?\)")
_INTEGER_RANGE_RE = re.compile(r"(?<![\d.])\((\d{1,6})-(\d{1,6})\)")
_FRACTION_RE = re.compile(r"(?:0(?:\.\d{1,6})?|1(?:\.0{1,6})?)\Z")
_NATIVE_PROPERTY_RE = re.compile(
    r"^(?:Quality|LevelReq|Item Level|Energy Shield|Armour|Evasion|Spirit|Runic Ward|Sockets|"
    r"Rune|Requires|Charm Slots|Unique ID|League|Unreleased|Crafted|Prefix|Suffix|Catalyst|"
    r"CatalystQuality|Talisman Tier|Radius|Limited to|Grants Skill):",
    re.I,
)
_SLOT_MAP: dict[str, Slot] = {
    "weapon 1": "wand", "weapon 2": "focus",
    "helmet": "helmet", "body armour": "body_armour", "gloves": "gloves", "boots": "boots",
    "belt": "belt", "ring 1": "ring_1", "ring 2": "ring_2", "amulet": "amulet",
    "charm 1": "charm_1", "charm 2": "charm_2", "charm 3": "charm_3",
}
_FLAGS = {"Corrupted", "Twice Corrupted", "Mirrored", "Sanctified", "Unidentified"}


def _document(code: str) -> ET.Element:
    if not isinstance(code, str) or not code.strip() or len(code) > MAX_CODE_LENGTH:
        raise ValueError(INVALID_CODE)
    xml = code.strip().lstrip("\ufeff")
    if not xml.startswith("<"):
        text = "".join(xml.split())
        if not _CODE_RE.fullmatch(text):
            raise ValueError(INVALID_CODE)
        bare = text.rstrip("=")
        if len(bare) % 4 == 1 or ("=" in text and len(text) % 4):
            raise ValueError(INVALID_CODE)
        try:
            packed = base64.b64decode(bare + "=" * (-len(bare) % 4), b"-_", validate=True)
        except (ValueError, binascii.Error):
            raise ValueError(INVALID_CODE) from None

        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoder = zlib.decompressobj(wbits)
                unpacked = decoder.decompress(packed, MAX_XML_BYTES + 1)
            except zlib.error:
                continue
            if len(unpacked) > MAX_XML_BYTES or decoder.unconsumed_tail:
                raise ValueError("Der entpackte PoB2-Code ist zu groß.")
            if not decoder.eof or decoder.unused_data:
                continue
            try:
                xml = unpacked.decode("utf-8-sig")
            except UnicodeError:
                raise ValueError(INVALID_CODE) from None
            break
        else:
            raise ValueError(INVALID_CODE)

    # The standard XML parser never needs any user-supplied entity declarations.
    if "\x00" in xml or _DECLARATION_RE.search(xml):
        raise ValueError(INVALID_CODE)
    try:
        if len(xml.encode("utf-8")) > MAX_XML_BYTES:
            raise ValueError(INVALID_CODE)
        root = ET.fromstring(xml)
    except (ET.ParseError, UnicodeError, LookupError, ValueError):
        raise ValueError(INVALID_CODE) from None
    if root.tag != "PathOfBuilding2":
        raise ValueError(INVALID_CODE)
    return root


def _tagged_line(line: str) -> tuple[dict[str, str], str]:
    tags = {}
    while match := _TAG_RE.match(line):
        key, _, content = match.group(1).partition(":")
        # A pasted game advanced mod header is not PoB's compact {tag} syntax.
        if not re.fullmatch(r"[a-zA-Z]+", key):
            break
        tags[key.lower()] = content
        line = line[match.end():]
    return tags, line


def _expected_class(slot: Slot, base: str, explicit_class: str | None) -> str:
    if explicit_class:
        item_class = canonical_item_class(explicit_class)
    elif slot in {"wand", "focus"}:
        # Weapon 1/2 is a hand position, not an item type. Never label an unknown
        # weapon or shield "Wands" or "Foci" solely because of its slot.
        weapon = re.search(r"\b(Wand|Staff|Stave|Focus)(?: of .+)?\Z", base, re.I)
        item_class = (
            {"wand": "Wands", "staff": "Staves", "stave": "Staves", "focus": "Foci"}
            .get(weapon[1].lower()) if weapon else None
        )
    else:
        item_class = SLOT_CLASSES[slot]
    if item_class == SLOT_CLASSES[slot] or (slot == "wand" and item_class == "Staves"):
        return item_class
    raise ValueError("Itemtyp wird in diesem Slot nicht unterstützt")


def _header(tags: dict[str, str], *, implicit: bool, unique: bool) -> str | None:
    affix = "Prefix" if "prefix" in tags else "Suffix" if "suffix" in tags else ""
    if "rune" in tags:
        kind = "Rune"
    elif "desecrated" in tags:
        kind = ("Desecrated " + affix).strip()
    elif "crafted" in tags:
        kind = ("Crafted " + affix).strip()
    elif implicit:
        kind = "Implicit"
    elif affix:
        kind = affix
    elif unique:
        kind = "Unique"
    else:
        return None
    mod_tags = ", ".join(part.strip() for part in tags.get("tags", "").split(",") if part.strip())
    suffix = " — " + mod_tags if mod_tags else ""
    return "{ " + kind + " Modifier" + suffix + " }"


def _restore_roll(effect: str, ratio: str) -> str:
    """Resolve only a simple integer roll encoded directly in PoB's modifier."""
    if not _FRACTION_RE.fullmatch(ratio):
        raise ValueError("PoB enthält einen Wertebereich statt eines eindeutigen Rolls")

    def replace(match: re.Match[str]) -> str:
        low, high = map(int, match.groups())
        number = Decimal(low) + Decimal(ratio) * (high - low)
        exact = number.to_integral_value()
        # PoB serializes the fraction rounded to six decimal places; require a
        # whole-number result within just that rounding error, never round by guess.
        tolerance = Decimal("0.0000005") * abs(high - low)
        if high < low or abs(number - exact) > tolerance:
            raise ValueError("PoB enthält einen Wertebereich statt eines eindeutigen Rolls")
        return str(exact) + match[0]

    restored = _INTEGER_RANGE_RE.sub(replace, effect)
    if _UNROLLED_RE.search(restored):
        raise ValueError("PoB enthält einen Wertebereich statt eines eindeutigen Rolls")
    return restored


def _item_text(slot: Slot, item: ET.Element) -> tuple[str, str | None]:
    raw = item.text or ""
    if len(raw) > 20_000:
        raise ValueError("Itemtext ist zu lang")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    existing_class = None
    if lines and (class_match := _CLASS_RE.fullmatch(lines[0])):
        existing_class = class_match[1]
        lines = lines[1:]

    rarity_match = _RARITY_RE.fullmatch(lines[0]) if lines else None
    if not rarity_match:
        raise ValueError("PoB-Itemtext nicht lesbar")
    rarity = rarity_match[1].title()
    identity_count = 2 if rarity in {"Rare", "Unique"} else 1
    identity = lines[1:identity_count + 1]
    if len(identity) != identity_count or any(
        tag == "--------" or ":" in tag or tag.startswith("{") for tag in identity
    ):
        raise ValueError("Itemname oder Basis fehlt")
    item_class = _expected_class(slot, identity[-1], existing_class)
    tail = lines[identity_count + 1:]

    if "--------" in tail:
        # The source already contains game-style tooltip blocks. Preserve them.
        return "\n".join([f"Item Class: {item_class}", f"Rarity: {rarity}", *identity, *tail]), None

    props: list[str] = []
    effects: list[str] = []
    flags: list[str] = []
    # Catalysts and corruption may scale a native roll beyond its raw fraction.
    scaled_roll = any(line.startswith(("Catalyst:", "CatalystQuality:")) for line in tail)
    saw_implicit_marker = any(_IMPLICIT_RE.fullmatch(line) for line in tail)
    in_effects = not saw_implicit_marker
    implicit_count = 0
    notes: set[str] = set()
    for line in tail:
        if match := _IMPLICIT_RE.fullmatch(line):
            implicit_count = int(match[1])
            in_effects = True
            continue
        if line in _FLAGS:
            if line == "Twice Corrupted":
                flags.append("Corrupted")
                notes.add("doppelte Verderbnis nur als „Verderbt“ abgebildet")
            elif line in {"Mirrored", "Sanctified"}:
                # The game's parser otherwise mistakes these for affixes.
                notes.add(f"Status {line} nicht abgebildet")
            else:
                flags.append(line)
            continue
        if not in_effects or (not saw_implicit_marker and _NATIVE_PROPERTY_RE.search(line)):
            if match := _LEVEL_RE.fullmatch(line):
                props.append("Requires: Level " + match[1])
            elif match := _CAPACITY_RE.fullmatch(line):
                # Translate the explicit capacity to the syntax the belt reader understands.
                props.append("Has " + match[1] + " Charm Slots")
            elif line.startswith(("Prefix:", "Suffix:", "Crafted:", "Unique ID:", "League:", "Rune:",
                                     "Catalyst:", "CatalystQuality:")):
                notes.add("PoB-Metadaten nicht als Affixe gewertet")
            else:
                props.append(line)
            continue

        tags, effect = _tagged_line(line)
        is_implicit = implicit_count > 0
        implicit_count = max(0, implicit_count - 1)
        if "disabled" in tags:
            notes.add("deaktivierte PoB-Zeile ausgelassen")
            continue
        if tags.keys() & {"variant", "group", "version", "base", "corruptedrange", "custom"}:
            raise ValueError("PoB-Variante, nicht aufgelöster Roll oder benutzerdefinierter Mod")
        if _UNROLLED_RE.search(effect):
            if scaled_roll or "range" not in tags:
                raise ValueError("PoB enthält einen Wertebereich statt eines eindeutigen Rolls")
            effect = _restore_roll(effect, tags["range"])
        if effect:
            if effects:
                effects.append("--------")
            header = _header(tags, implicit=is_implicit, unique=rarity == "Unique")
            if header:
                effects.append(header)
            effects.append(effect)
    warning = "; ".join(sorted(notes)) if notes else None
    # Keep one property block and one effect block even with no properties.
    # This ensures bare modifier lines are not treated as unknown header text.
    return "\n".join([
        f"Item Class: {item_class}", f"Rarity: {rarity}", *identity,
        "--------", *props, "--------", *effects,
        *(["--------", *flags] if flags else []),
    ]), warning


def _slot_info(name: str, second: bool) -> tuple[Slot | None, bool]:
    normalized = name.casefold().strip()
    if normalized in {"weapon 1", "weapon 2", "weapon 1 swap", "weapon 2 swap"}:
        is_swap = normalized.endswith(" swap")
        return _SLOT_MAP[normalized.removesuffix(" swap")], is_swap == second
    return _SLOT_MAP.get(normalized), True


def parse_pob_equipment(code: str) -> tuple[dict[Slot, str], list[str]]:
    """Return a partial canonical equipment import and user-visible omissions."""

    root = _document(code)
    items = root.find("Items")
    if items is None:
        raise ValueError(NO_EQUIPMENT)

    sets = items.findall("ItemSet")
    active_id = items.get("activeItemSet")
    if sets:
        if active_id is None and len(sets) == 1:
            active = sets[0]
        else:
            matches = [candidate for candidate in sets if candidate.get("id") == active_id]
            if active_id is None or len(matches) != 1:
                raise ValueError("Das aktive PoB2-Itemset ist nicht eindeutig ausgewählt.")
            active = matches[0]
    else:
        active = items
    second_weapon_set = active.get("useSecondWeaponSet", items.get("useSecondWeaponSet")) == "true"
    index: dict[str, ET.Element] = {}
    for item in items.findall("Item"):
        if (item_id := item.get("id")):
            if item_id in index:
                raise ValueError("Der PoB2-Code enthält doppelte Item-IDs.")
            index[item_id] = item

    result: dict[Slot, str] = {}
    warnings: list[str] = []
    staff_equipped = False
    for node in active.findall("Slot"):
        name = node.get("name", "")
        reference = node.get("itemId", "")
        if reference in {"", "0"}:
            continue
        slot, is_active = _slot_info(name, second_weapon_set)
        if not is_active:
            continue
        label = " ".join(name.split())[:55] or "Unbekannter Slot"
        if slot is None:
            warnings.append(label + ": Slot wird von der App nicht unterstützt.")
            continue
        if reference not in index:
            warnings.append(label + ": Item-Daten fehlen.")
            continue
        if slot in result:
            raise ValueError("Das aktive PoB2-Set belegt denselben Slot mehrfach.")
        try:
            converted, warning = _item_text(slot, index[reference])
            parsed = parse_import_item(slot, converted)
            if parsed.item_class != SLOT_CLASSES[slot] and not (
                slot == "wand" and parsed.item_class == "Staves"
            ):
                raise ValueError("Item passt nicht zum Slot")
        except ValueError as exc:
            detail = str(exc)
            # Do not expose Pydantic diagnostics, input item text or traceback details.
            safe = {
                "Itemtext ist zu lang", "PoB-Itemtext nicht lesbar", "Itemname oder Basis fehlt",
                "Itemtyp wird in diesem Slot nicht unterstützt", "Item passt nicht zum Slot",
                "PoB-Variante, nicht aufgelöster Roll oder benutzerdefinierter Mod",
                "PoB enthält einen Wertebereich statt eines eindeutigen Rolls",
            }
            reason = detail if detail in safe else "Itemtext nicht importierbar"
            warnings.append(f"{label}: {reason}.")
            continue
        result[slot] = converted
        if slot == "wand" and parsed.item_class == "Staves":
            staff_equipped = True
        if warning:
            warnings.append(label + ": " + warning + ".")

    if staff_equipped and "focus" in result:
        del result["focus"]
        warnings.append("Weapon 2: Fokus nicht übernommen, weil der Stab beide Hände belegt.")
    if not result:
        raise ValueError(NO_EQUIPMENT + (" " + warnings[0] if warnings else ""))
    return result, list(dict.fromkeys(warnings))[:40]
