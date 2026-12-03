"""Minimal MSBT (LMS message) reader/writer for the remake's ``Mals`` archives.

Only the layout used by the game's ``ActorMsg`` files is supported: UTF-8
text, little-endian, sections ``LBL1`` and ``TXT2`` only. :func:`load` then :func:`dump` reproduces the source bytes.

Get-item boxes look up ``<actor>_Name``, ``<actor>_Caption``,
``<actor>_GetMessage`` and ``<actor>_GetCaption`` in
``ActorMsg/PouchContent.msbt``. A new pouch actor without these labels opens an
empty message box that can never be closed, so every fabricated actor needs them.
"""
import difflib
import re
import struct

MAGIC = b'MsgStdBn'
PAD = b'\xab'
POUCH_SUFFIXES = ('Name', 'Caption', 'GetCaption', 'GetMessage', 'ShopCaption')
DEFAULT_POUCH_ACTOR_ALIASES = {
    'TBox_Rupee_Green': 'Obj_Rupee_Green',
    'TBox_Rupee_Blue': 'Obj_Rupee_Blue',
    'TBox_Rupee_Red': 'Obj_Rupee_Red',
    'TBox_Rupee_Purple': 'Obj_Rupee_Purple',
    'TBox_Rupee_Gold': 'Obj_Rupee_Gold',
    'TBox_Rupee_Silver': 'Obj_Rupee_Silver',
    'TBox_ArrowBundle_Small': 'Obj_ArrowBundle_Small',
    'TBox_ArrowBundle_Medium': 'Obj_ArrowBundle_Medium',
    'TBox_ArrowBundle_Large': 'Obj_ArrowBundle_Large',
    'TBox_Shield_Deku': 'Weapon_Shield_Deku',
    'TBox_Shield_Hylian': 'Weapon_Shield_Hylian',
    'Tbox_MagicJar_Large': 'Obj_MagicJar_Large',
}
_TOKEN_RE = re.compile(r'\w+|\s+|[^\w\s]+', re.UNICODE)


def label_hash(label, buckets):
    value = 0
    for char in label.encode('utf-8'):
        value = (value * 0x492 + char) & 0xffffffff
    return value % buckets


class Msbt:
    def __init__(self, header, sections, labels, texts, buckets):
        self.header = header          # raw 0x20-byte header
        self.sections = sections      # [(magic, raw body)] in file order
        self.labels = labels          # label -> text index
        self.texts = texts            # list of raw text bytes (NUL-terminated)
        self.buckets = buckets

    def get(self, label):
        index = self.labels.get(label)
        return None if index is None else self.texts[index]

    def add(self, label, text):
        """Add a new label with plain UTF-8 ``text`` (no control tags)."""
        if label in self.labels:
            raise ValueError('Label already present: ' + label)
        raw = text.encode('utf-8')
        if b'\0' in raw or b'\x0e' in raw or b'\x0f' in raw:
            raise ValueError('Invalid message text.')
        self.labels[label] = len(self.texts)
        self.texts.append(raw + b'\0')

    def add_copy(self, label, source):
        """Add a new label holding the text of label ``source`` (control tags included)."""
        if label in self.labels:
            raise ValueError('Label already present: ' + label)
        raw = self.get(source)
        if raw is None:
            raise ValueError('Message not found: ' + source)
        self.labels[label] = len(self.texts)
        self.texts.append(raw)

    def set_raw(self, label, raw):
        """Insert or update ``label`` with NUL-terminated MSBT message bytes (preserving control tags)."""
        if not isinstance(raw, (bytes, bytearray)) or not raw.endswith(b'\0'):
            raise ValueError('MSBT raw message must be NUL-terminated bytes.')
        raw_bytes = bytes(raw)
        existing_idx = self.labels.get(label)
        if existing_idx is not None:
            if not any(other != label and idx == existing_idx for other, idx in self.labels.items()):
                self.texts[existing_idx] = raw_bytes
                return
        self.labels[label] = len(self.texts)
        self.texts.append(raw_bytes)


def load(data):
    if data[:8] != MAGIC or data[8:10] != b'\xff\xfe' or data[0x0c] != 0:
        raise ValueError('Unsupported MSBT (UTF-8 little-endian expected).')
    count = struct.unpack_from('<H', data, 0x0e)[0]
    offset, sections = 0x20, []
    for _ in range(count):
        magic = data[offset:offset + 4]
        size = struct.unpack_from('<I', data, offset + 4)[0]
        sections.append((magic, data[offset + 0x10:offset + 0x10 + size]))
        offset = (offset + 0x10 + size + 15) & ~15
    if offset != len(data) or struct.unpack_from('<I', data, 0x12)[0] != len(data):
        raise ValueError('Unexpected MSBT size.')
    body = dict(sections)
    if set(body) != {b'LBL1', b'TXT2'}:
        raise ValueError('Sections MSBT inattendues.')
    lbl = body[b'LBL1']
    buckets = struct.unpack_from('<I', lbl, 0)[0]
    labels = {}
    for bucket in range(buckets):
        number, position = struct.unpack_from('<II', lbl, 4 + 8 * bucket)
        for _ in range(number):
            length = lbl[position]
            name = lbl[position + 1:position + 1 + length].decode('utf-8')
            labels[name] = struct.unpack_from('<I', lbl, position + 1 + length)[0]
            position += 5 + length
    txt = body[b'TXT2']
    number = struct.unpack_from('<I', txt, 0)[0]
    offsets = list(struct.unpack_from(f'<{number}I', txt, 4)) + [len(txt)]
    texts = [txt[offsets[i]:offsets[i + 1]] for i in range(number)]
    return Msbt(data[:0x20], sections, labels, texts, buckets)


def _txt2(texts):
    head = bytearray(struct.pack('<I', len(texts)))
    position = 4 + 4 * len(texts)
    for text in texts:
        head += struct.pack('<I', position)
        position += len(text)
    return bytes(head) + b''.join(texts)


def dump(message):
    out = bytearray(message.header)
    for magic, raw in message.sections:
        if magic == b'LBL1':
            raw = _lbl1(raw, message)
        elif magic == b'TXT2':
            raw = _txt2(message.texts)
        out += magic + struct.pack('<I', len(raw)) + bytes(8) + raw
        out += PAD * (-len(out) % 16)
    struct.pack_into('<I', out, 0x12, len(out))
    return bytes(out)


def _lbl1(raw, message):
    """Rebuild LBL1, keeping the source order of each bucket and appending new labels."""
    buckets = message.buckets
    known = []
    for bucket in range(buckets):
        number, position = struct.unpack_from('<II', raw, 4 + 8 * bucket)
        entries = []
        for _ in range(number):
            length = raw[position]
            entries.append(raw[position + 1:position + 1 + length].decode('utf-8'))
            position += 5 + length
        known.append(entries)
    seen = {name for entries in known for name in entries}
    for name in message.labels:
        if name not in seen:
            known[label_hash(name, buckets)].append(name)
    head = bytearray(struct.pack('<I', buckets))
    body = bytearray()
    start = 4 + 8 * buckets
    for entries in known:
        head += struct.pack('<II', len(entries), start + len(body))
        for name in entries:
            encoded = name.encode('utf-8')
            body += bytes([len(encoded)]) + encoded + struct.pack('<I', message.labels[name])
    return bytes(head + body)


def tokenize_msbt_message(raw):
    """Split a NUL-terminated UTF-8 MSBT message into atomic control-tag and text tokens, or None."""
    if not isinstance(raw, (bytes, bytearray)) or not raw.endswith(b'\0'):
        return None
    body = bytes(raw[:-1])
    tokens = []
    pos = 0
    text_buf = bytearray()

    def _flush_text():
        if not text_buf:
            return True
        try:
            decoded = text_buf.decode('utf-8')
        except UnicodeDecodeError:
            return False
        text_buf.clear()
        for piece in _TOKEN_RE.findall(decoded):
            tokens.append(piece.encode('utf-8'))
        return True

    n = len(body)
    while pos < n:
        b = body[pos]
        if b == 0x0E:
            if not _flush_text() or pos + 7 > n:
                return None
            _, _, arg_len = struct.unpack_from('<HHH', body, pos + 1)
            end = pos + 7 + arg_len
            if end > n:
                return None
            tokens.append(body[pos:end])
            pos = end
        elif b == 0x0F:
            if not _flush_text() or pos + 5 > n:
                return None
            tokens.append(body[pos:pos + 5])
            pos += 5
        elif b == 0:
            return None
        else:
            text_buf.append(b)
            pos += 1
    if not _flush_text():
        return None
    return tokens


def _diff_edits(base_toks, side_toks):
    matcher = difflib.SequenceMatcher(None, base_toks, side_toks, autojunk=False)
    edits = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            edits.append((i1, i2, side_toks[j1:j2]))
    return edits


def merge_msbt_text_three_way(base_raw, left_raw, right_raw):
    """3-way merge two MSBT messages sharing ``base_raw``, preserving disjoint edits and control tags."""
    if left_raw == base_raw or left_raw == right_raw:
        return bytes(right_raw)
    if right_raw == base_raw:
        return bytes(left_raw)
    b_toks = tokenize_msbt_message(base_raw)
    l_toks = tokenize_msbt_message(left_raw)
    r_toks = tokenize_msbt_message(right_raw)
    if b_toks is None or l_toks is None or r_toks is None:
        return bytes(right_raw)

    l_edits = _diff_edits(b_toks, l_toks)
    r_edits = _diff_edits(b_toks, r_toks)
    out = []
    cur = 0
    li = 0
    ri = 0
    while li < len(l_edits) or ri < len(r_edits):
        if ri >= len(r_edits) or (li < len(l_edits) and l_edits[li][1] <= r_edits[ri][0] and (
            l_edits[li][0] < r_edits[ri][0] or l_edits[li][1] < r_edits[ri][1]
        )):
            s, e, rep = l_edits[li]
            out.extend(b_toks[cur:s])
            out.extend(rep)
            cur = e
            li += 1
        elif li >= len(l_edits) or (r_edits[ri][1] <= l_edits[li][0] and (
            r_edits[ri][0] < l_edits[li][0] or r_edits[ri][1] < l_edits[li][1]
        )):
            s, e, rep = r_edits[ri]
            out.extend(b_toks[cur:s])
            out.extend(rep)
            cur = e
            ri += 1
        else:
            # Overlapping token span: if exact same base span, prefer right (higher-priority layer);
            # otherwise fall back to right_raw as a whole to avoid malformed grammar/tags.
            ls, le, _ = l_edits[li]
            rs, re_, rrep = r_edits[ri]
            if ls == rs and le == re_:
                out.extend(b_toks[cur:rs])
                out.extend(rrep)
                cur = re_
                li += 1
                ri += 1
            else:
                return bytes(right_raw)
    out.extend(b_toks[cur:])
    return b''.join(out) + b'\0'


def normalize_msbt_terminators(data):
    """Return ``data`` with every message NUL-terminated (some mod tools drop the trailing NUL).

    Unchanged bytes are returned when every message is already terminated or the MSBT cannot be parsed.
    """
    if data is None:
        return None
    try:
        message = load(data)
    except Exception:
        return data
    if all(text.endswith(b'\0') for text in message.texts):
        return data
    message.texts = [text if text.endswith(b'\0') else bytes(text) + b'\0' for text in message.texts]
    return dump(message)


def merge_msbt_layers_with_bases(target_base_data, layers):
    """Merge ``[(layer_msbt_bytes, layer_base_msbt_bytes), ...]`` per-label onto ``target_base_data``.

    Messages missing their trailing NUL (written by some mod tools) are normalized first, so a label
    that only differs from vanilla by that terminator is not mistaken for an edit.
    Returns ``(merged_msbt_bytes, modified_label_count)``.
    """
    target_base_data = normalize_msbt_terminators(target_base_data)
    layers = [
        (normalize_msbt_terminators(blob), normalize_msbt_terminators(own_base))
        for blob, own_base in (layers or ())
    ]
    if not layers:
        if target_base_data is None:
            raise ValueError('No MSBT layers provided.')
        return bytes(target_base_data), 0

    if target_base_data is not None and all(l_base == target_base_data for _, l_base in layers):
        effective = [bytes(blob) for blob, _ in layers if blob != target_base_data]
        if not effective:
            return bytes(target_base_data), 0
        if len(effective) == 1:
            base_m = load(target_base_data)
            one_m = load(effective[0])
            diff_cnt = sum(1 for lbl, idx in one_m.labels.items() if one_m.texts[idx] != base_m.get(lbl))
            return effective[0], diff_cnt

    working = load(target_base_data if target_base_data is not None else layers[0][0])
    target_base_m = load(target_base_data) if target_base_data is not None else None
    touched = set()
    base_cache = {}
    if target_base_data is not None:
        base_cache[bytes(target_base_data)] = target_base_m

    start_idx = 0 if target_base_data is not None else 1
    for blob, own_base in layers[start_idx:]:
        layer_m = load(blob)
        own_base_m = None
        if own_base is not None:
            own_key = bytes(own_base)
            own_base_m = base_cache.get(own_key)
            if own_base_m is None:
                own_base_m = load(own_key)
                base_cache[own_key] = own_base_m

        for lbl, idx in layer_m.labels.items():
            l_raw = layer_m.texts[idx]
            ref_base = own_base_m if own_base_m is not None else target_base_m
            b_raw = ref_base.get(lbl) if ref_base is not None else working.get(lbl)
            if l_raw == b_raw:
                continue
            cur_raw = working.get(lbl)
            if lbl in touched and cur_raw is not None and b_raw is not None and cur_raw != l_raw:
                merged_raw = merge_msbt_text_three_way(b_raw, cur_raw, l_raw)
                working.set_raw(lbl, merged_raw)
            else:
                working.set_raw(lbl, l_raw)
            touched.add(lbl)

    if not touched and target_base_data is not None:
        return bytes(target_base_data), 0
    return dump(working), len(touched)


def merge_msbt_layers(base_data, layer_blobs):
    """Merge 1+ MSBT byte buffers per-label against optional ``base_data``."""
    return merge_msbt_layers_with_bases(base_data, [(b, base_data) for b in layer_blobs])


def _split_pouch_stem(label):
    for suffix in POUCH_SUFFIXES:
        tail = '_' + suffix
        if label.endswith(tail) and len(label) > len(tail):
            return label[:-len(tail)], suffix
    return None, None


def ensure_pouch_shop_captions(pouch_msbt_bytes, actor_aliases=None):
    """Populate missing ``<actor>_Name`` and ``<actor>_ShopCaption`` labels in ``ActorMsg/PouchContent.msbt``.

    Ensures randomized items placed on shop shelves (including ``TBox_Rupee_*``,
    souls, keys, progressive tokens, fake traps, AP items, and quest items) display
    proper names and descriptions in ``ShopBuy_00`` and shopkeeper dialogue.
    """
    message = load(pouch_msbt_bytes)
    aliases = dict(DEFAULT_POUCH_ACTOR_ALIASES)
    if actor_aliases:
        for k, v in actor_aliases.items():
            ks, vs = str(k or ''), str(v or '')
            if ks and vs and ks != vs and not ks.startswith(('Obj_Rando', 'Shop_Rando')):
                aliases.setdefault(ks, vs)

    added = 0
    for src_actor, dst_actor in sorted(DEFAULT_POUCH_ACTOR_ALIASES.items()):
        for suffix in ('Name', 'GetMessage', 'GetCaption', 'Caption'):
            dst_lbl = f'{dst_actor}_{suffix}'
            src_lbl = f'{src_actor}_{suffix}'
            if src_lbl not in message.labels and dst_lbl in message.labels:
                message.add_copy(src_lbl, dst_lbl)
                added += 1

    stems = set()
    for lbl in message.labels:
        stem, suffix = _split_pouch_stem(lbl)
        if stem and suffix:
            stems.add(stem)
    for src_actor, dst_actor in aliases.items():
        if dst_actor in stems:
            stems.add(src_actor)

    for actor in sorted(stems):
        alias = aliases.get(actor)
        name_lbl = f'{actor}_Name'
        if name_lbl not in message.labels and alias and f'{alias}_Name' in message.labels:
            message.add_copy(name_lbl, f'{alias}_Name')
            added += 1

        shop_lbl = f'{actor}_ShopCaption'
        if shop_lbl in message.labels:
            continue
        candidates = [f'{actor}_Caption', f'{actor}_GetCaption']
        if alias:
            candidates.extend([f'{alias}_ShopCaption', f'{alias}_Caption', f'{alias}_GetCaption'])
        candidates.append(name_lbl)
        if alias:
            candidates.append(f'{alias}_Name')
        source_lbl = next((c for c in candidates if c in message.labels), None)
        if source_lbl is not None:
            message.add_copy(shop_lbl, source_lbl)
            added += 1

    if not added:
        return bytes(pouch_msbt_bytes), 0
    return dump(message), added
