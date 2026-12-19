from collections import Counter
from datetime import datetime
from itertools import accumulate, cycle
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageOps

FIVE_PHOTO_STYLES = (False, True, True)  # Grande centrale, puis deux planches privilégiant les paires.

try:
    from tools.tools import calculate_hash
except ModuleNotFoundError:
    from tools import calculate_hash


MONTHS = ('janvier', 'février', 'mars', 'avril', 'mai', 'juin',
          'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre')


def period(post):
    title = post['title'].strip().casefold()
    for month, name in enumerate(MONTHS, 1):
        if match := re.fullmatch(re.escape(name) + r'\s+(\d{4})', title):
            return int(match[1]), month
    date = datetime.fromisoformat(post['pub_date_str'])
    return date.year, date.month


def prepare_images(soup, post, directory):
    for figure in soup.find_all('figure'):
        caption = figure.find('figcaption')
        if caption:
            for image in figure.find_all('img'):
                if not image.get('alt'):
                    image['alt'] = caption.get_text(' ', strip=True)
            caption.decompose()
        figure.unwrap()
    for image in soup.find_all('img'):
        source = image.get('src', '')
        if not source or urlsplit(source).scheme or source.startswith('//'):
            raise ValueError(f"{post['path_md']} : image carnet non locale : {source}")
        path = Path(post['source_path']).parent / unquote(source)
        target = directory / f'{calculate_hash(str(path))}.jpg'
        if not target.is_file():
            directory.mkdir(parents=True, exist_ok=True)
            with Image.open(path) as original:
                picture = ImageOps.exif_transpose(original).convert('RGBA')
                background = Image.new('RGBA', picture.size, 'white')
                background.alpha_composite(picture)
                background.convert('RGB').save(target, quality=95, subsampling=0, optimize=True)
        image['src'] = target.as_posix()
        caption = image.get('alt', '')
        if match := re.search(r'(?:^|\s)(\d{1,3})%\s*$', caption):
            if 1 <= int(match[1]) <= 100:
                image['width'] = match[1] + '%'
                caption = caption[:match.start()].rstrip()
        image['alt'] = re.sub(r'(?:^|\s+)(?:thumb|poster|background)$', '', caption)


def raw(text):
    return {'t': 'RawBlock', 'c': ['latex', text]}


def images(node):
    if isinstance(node, list):
        found = []
        for child in list(node):
            if isinstance(child, dict) and child.get('t') == 'Image':
                found.append(child)
                node.remove(child)
            else:
                found.extend(images(child))
        return found
    if isinstance(node, dict):
        return images(node.get('c', []))
    return []


def photo_rows(group, wide, pair_first=False, sizes=None):
    if not wide:
        return [[record] for record in group]
    force_rows = sizes is not None
    sizes = sizes or {3: (2, 1) if pair_first else (1, 2), 4: (2, 2), 5: (2, 1, 2),
             6: (3, 3), 7: (2, 3, 2), 8: (3, 2, 3), 9: (3, 3, 3)}.get(len(group), (len(group),))
    offsets = list(accumulate((0, *sizes)))
    rows = [group[start:end] for start, end in zip(offsets, offsets[1:])]
    if not force_rows and len(group) < 4:
        for row in rows:
            ratios = []
            for image, _ in row:
                with Image.open(image['c'][2][0]) as source:
                    ratios.append(source.width / source.height)
            if max(ratios) > 1.05 * min(ratios):
                return None
    return rows


def photo_order(record):
    image, date = record
    day = date.partition(' ')[0]
    number = image['c'][0][0].rpartition('-')[2]
    return int(day) if day.isdecimal() else 0, int(number) if number.isdecimal() else 0


def common_ratio(group):
    ratios = []
    for image, _ in group:
        with Image.open(image['c'][2][0]) as source:
            ratios.append(source.width / source.height)
    return max(ratios, key=lambda ratio: sum(max(ratio, other) <= 1.05 * min(ratio, other) for other in ratios))


def photo_cell(record, width, crop_ratio=None, scale='', caption_width=None):
    from export_pdf import latex_text, plain_text

    image, date = record
    picture = f'\\ArchiveMontageImage{scale}{{{image["c"][0][0]}}}{{{image["c"][2][0]}}}'
    if crop_ratio is not None:
        with Image.open(image['c'][2][0]) as source:
            dpi_x, dpi_y = source.info.get('dpi', (72, 72))
            horizontal = max(0, source.width - source.height * crop_ratio) * 36 / dpi_x
            vertical = max(0, source.height - source.width / crop_ratio) * 36 / dpi_y
        if horizontal or vertical:
            picture += (f'[trim={{{horizontal:.5f}bp {vertical:.5f}bp '
                        f'{horizontal:.5f}bp {vertical:.5f}bp}},clip]')
    legend = plain_text(image['c'][1]).strip()
    legend = latex_text(f'{date} — {legend}' if legend else date)
    if caption_width:
        legend = rf'\parbox{{{caption_width}}}{{\centering {legend}}}'
    return (f'\\begin{{minipage}}[t]{{{width}}}\\centering{picture}\\par'
            f'{{\\CaptionFont {legend}\\par}}\\end{{minipage}}%')


def photo_row(row, crop_ratio, scale=''):
    if len(row) == 1:
        image, _ = row[0]
        width = f'{float(dict(image["c"][0][2]).get("width", "100%").rstrip("%")) / 100:.3f}\\linewidth'
        cells = photo_cell(row[0], width, scale=scale)
    else:
        width = rf'\dimexpr(\linewidth-{len(row) - 1}\columnsep)/{len(row)}\relax'
        cells = '\n\\hspace{\\columnsep}%\n'.join(photo_cell(record, width, crop_ratio) for record in row)
    return '\\noindent\\makebox[\\linewidth][c]{%\n' + cells + '\n}\\par'


def photos(group, wide, pair_first=False, sizes=None, full_height=False, crop_ratio=None, prioritize_pairs=False):
    if crop_ratio is None and wide and len(group) >= 2:
        crop_ratio = common_ratio(group)
    rows = photo_rows(group, wide, pair_first, sizes) or photo_rows(group, False)
    scale = r'[\ArchiveSingleScale]' if wide and (len(group) == 3 or prioritize_pairs) else ''
    body = '\n\\par\\vspace{2mm}\n'.join(photo_row(row, crop_ratio, scale) for row in rows)
    height = {3: .9, 5: 1}.get(len(group), .8)
    command = f'\\ArchiveFitMontage[{1 if full_height else height}\\textheight]' if wide else r'\ArchiveColumnPhotos[0.8]'
    return raw(command + '{%\n' + body + '\n}')


class ColumnPhoto(dict):
    def __init__(self, record, block):
        self.record = record
        super().__init__(block)


class PhotoSheet(dict):
    def __init__(self, records, pair_first=False, sizes=None, full_height=False, five_styles=None):
        records = self.records = tuple(sorted(records, key=photo_order))
        self.ids = [image['c'][0][0] for image, _ in records]
        self.month = int(self.ids[0].split('-')[0])
        self.sizes = sizes
        prioritize_pairs = len(records) == 5 and five_styles is not None and next(five_styles)
        montage = photos(records, True, pair_first, sizes, full_height, prioritize_pairs=prioritize_pairs)['c'][1]
        taller = {7: (2, 1, 2, 2), 8: (2, 2, 2, 2)}.get(len(records))
        if taller:
            fallback = photos(records, True, sizes=(1,) * len(records))['c'][1]
            if sizes != taller:
                rows = photos(records, True, sizes=taller)['c'][1]
                fallback = rf'\ArchivePageRows{{{rows}}}{{{fallback}}}'
            montage = rf'\ArchivePageRows{{{montage}}}{{{fallback}}}'
        super().__init__(raw('\\ArchivePhotoSheet{\n' + montage + '\n}'))

    def split_four_two(self, following_page, rows):
        ratio = common_ratio(self.records)
        first = photos(self.records[:4], True, crop_ratio=ratio)['c'][1]
        second = photos(self.records[4:], True, sizes=rows, full_height=True, crop_ratio=ratio)['c'][1]
        return raw(f'\\ArchivePhotoSheet{{{first}}}\n\\ArchiveSheetFromPage{{{following_page}}}{{{second}}}')

    def diagonal_page(self):
        top, left, right, bottom = self.records[:3], self.records[3], self.records[4], self.records[5:]
        ratio = common_ratio(self.records)
        width = r'.52\linewidth'
        pair = ('\\ArchiveDiagonalPair{%\n' + photo_cell(left, width, ratio, caption_width=r'.8\linewidth')
                + '\n}{%\n' + photo_cell(right, width, ratio) + '\n}\\par')
        body = '\n\\par\\vspace{2mm}\n'.join((photo_row(top, ratio), pair, photo_row(bottom, ratio)))
        montage = '\\ArchiveDiagonalMontage{%\n' + body + '\n}'
        return raw(r'\ArchivePhotoSheet{\vbox to\textheight{' + montage + r'\vfil}}')


def article_blocks(blocks, post, new_year=False, photo_groups=None, five_styles=None):
    from export_pdf import latex_text, plain_text

    title = re.sub(rf'(?i)^({"|".join(MONTHS)})\s+\d{{4}}$', r'\1', post['title'].strip())
    result = [raw(f'\\ArchiveArticle{{{post["id"]}}}{{{latex_text(title)}}}')]
    year, month = period(post)
    date = f'{MONTHS[month - 1]} {year}'
    sections = []
    for block in blocks:
        if not sections or (block['t'] == 'Header' and block['c'][0] <= 2):
            sections.append([])
        sections[-1].append(block)
    pending = []
    grouped = {}
    photo_number = 0
    pair_first = post['id'] % 2 == 0
    if five_styles is None:
        five_styles = cycle(FIVE_PHOTO_STYLES)
    started = False
    first_heading = None
    after_image = False

    def emit_photos():
        nonlocal pending, pair_first
        if not pending:
            return
        sequence = sorted(pending, key=photo_order)
        pending = []
        for offset in range(0, len(sequence), 8):
            batch = sequence[offset:offset + 8]
            if len(batch) >= 4 or offset:
                result.append(raw(r'\ArchiveColumns'))
                result.append(PhotoSheet(batch, pair_first, five_styles=five_styles))
                continue
            groups = []
            remaining = batch
            while remaining:
                size = next((size for size in range(len(remaining), 1, -1)
                             if photo_rows(remaining[:size], True, pair_first)), 1)
                groups.append((remaining[:size], size > 1))
                remaining = remaining[size:]
            if any(wide for _, wide in groups):
                result.append(raw(r'\ArchiveColumns'))
                linear = '\n'.join(photos([record], False)['c'][1] for record in batch)
                result.append(raw('\\ArchiveMeasureSequence{\n' + linear + '\n}'))
            for index, (group, wide) in enumerate(groups):
                result.append(raw(r'\ArchiveColumns'))
                columns = '\n'.join(photos([record], False)['c'][1] for record in group)
                if wide:
                    picture = raw('\\ArchivePhotoLayout{\n' + photos(group, True, pair_first)['c'][1] + '\n}{\n' + columns + '\n}')
                else:
                    picture = ColumnPhoto(group[0], raw(columns))
                result.append(picture)
                if wide and len(group) == 3:
                    pair_first = not pair_first
                if not wide and index == len(groups) - 1:
                    result.append(raw(r'\par\addvspace{\ArchiveGrid}'))

    def add_photo(image):
        nonlocal photo_number
        identifier = f'{post["id"]}-{photo_number}'
        photo_number += 1
        image['c'][0][0] = identifier
        group = (photo_groups or {}).get(identifier)
        if group is None:
            pending.append((image, date))
            return
        records = grouped.setdefault(group, [])
        records.append((image, date))
        if len(records) == len(group):
            emit_photos()
            result.extend([raw(r'\ArchiveColumns'), PhotoSheet(records, pair_first, five_styles=five_styles)])
            del grouped[group]

    for section in sections:
        if section[0]['t'] == 'Header':
            if first_heading is None:
                first_heading = section[0]
            if match := re.search(r'\b([12]?\d|3[01])(?:er)?\b', plain_text(section[0]['c'][2])):
                day = int(match[1])
                datetime(year, month, day)
                date = f'{day} {MONTHS[month - 1]} {year}'
        content = [(block, images(block)) for block in section]
        has_text = any(block['t'] != 'Header' and plain_text(block).strip() for block, _ in content)
        if has_text and started:
            emit_photos()
        for block, pictures in content:
            if block['t'] == 'HorizontalRule':
                emit_photos()
                if not after_image:
                    result.extend([raw(r'\ArchiveColumns'), raw(r'\ArchiveSeparator')])
                after_image = False
                continue
            after_image = bool(pictures)
            text = plain_text(block).strip()
            if has_text and text:
                if block['t'] != 'Header' and started:
                    emit_photos()
                result.append(raw(r'\ArchiveColumns'))
                result.append(block)
                if block['t'] != 'Header':
                    result.append(raw(r'\ArchiveAfterText'))
                    started = True
                    emit_photos()
            if text and pictures:
                for image in pictures:
                    add_photo(image)
                    emit_photos()
            else:
                for image in pictures:
                    add_photo(image)
    if not started and first_heading is not None and photo_number:
        result.append(first_heading)
    if grouped:
        raise ValueError(f'{post["path_md"]} : regroupement de photos incomplet')
    emit_photos()
    result.append(raw(r'\ArchiveEnd'))
    if new_year:
        result.insert(0, raw(f'\\ArchiveYear{{{year}}}'))
    return result


def photo_plan(aux, articles):
    pages = {identifier: int(page) for identifier, page in re.findall(
        r'\\newlabel\{archive-photo-(\d+-\d+)\}\{\{[^}]*\}\{(\d+)\}', aux.read_text())}
    existing, full, protected, eights = set(), set(), set(), []
    for article in articles:
        for block in article:
            if block['t'] == 'RawBlock' and block['c'][1].startswith('\\ArchivePhotoSheet{'):
                identifiers = frozenset(re.findall(r'\\ArchiveMontageImage(?:\[[^]]*\])?\{(\d+-\d+)\}', block['c'][1]))
                existing.add(identifiers)
                if len(identifiers) >= 4:
                    protected.update(identifiers)
                if len(identifiers) in (8, 9):
                    full.update(identifiers)
                    if len(identifiers) == 8:
                        eights.append(tuple(sorted(identifiers, key=lambda identifier: int(identifier.rsplit('-', 1)[1]))))
    months = {}
    for identifier in pages.keys() - full:
        months.setdefault(identifier.rsplit('-', 1)[0], []).append(identifier)
    plan = {}

    def collect(window):
        window.sort(key=lambda identifier: int(identifier.rsplit('-', 1)[1]))
        start = 0
        while start < len(window):
            count = len(window) - start
            size = 9 if (count + 8) // 9 < (count + 7) // 8 else 8
            group = tuple(window[start:start + size])
            if len(group) >= 4 and frozenset(group) not in existing:
                plan.update((identifier, group) for identifier in group)
            start += size

    for identifiers in months.values():
        remaining = set(identifiers)
        while remaining:
            counts = Counter(pages[identifier] for identifier in remaining)
            page = min(counts, key=lambda number: (-sum(counts.get(neighbor, 0) for neighbor in (number - 1, number, number + 1)), -counts[number], number))
            window = [identifier for identifier in remaining if abs(pages[identifier] - page) <= 1]
            collect(window)
            remaining.difference_update(window)
    loose = pages.keys() - full - protected - plan.keys()
    pairs = sorted((abs(pages[identifier] - pages[frame[0]]), identifier, frame)
                   for frame in eights if frame[0] in pages
                   for identifier in loose
                   if identifier.rsplit('-', 1)[0] == frame[0].rsplit('-', 1)[0]
                   and abs(pages[identifier] - pages[frame[0]]) <= 1)
    for _, identifier, frame in pairs:
        if identifier not in plan and not any(member in plan for member in frame):
            group = tuple(sorted((*frame, identifier), key=lambda member: int(member.rsplit('-', 1)[1])))
            plan.update((member, group) for member in group)
    return plan


def move_final_photos(document, aux):
    labels = aux.read_text()
    ends = dict(re.findall(r'\\newlabel\{archive-end-(\d+)\}\{\{\}\{(\d+)\}', labels))
    months = {}
    for identifier, height, page in re.findall(r'\\newlabel\{archive-photo-(\d+-\d+)\}\{\{(\d+)\}\{(\d+)\}', labels):
        months.setdefault(identifier.split('-')[0], []).append((identifier, int(height), int(page)))
    candidates = set()
    for month, room, page in re.findall(r'\\newlabel\{archive-room-(\d+)\}\{\{(\d+)\}\{(\d+)\}', labels):
        if page != ends.get(month):
            continue
        tail = [item for item in months.get(month, ()) if item[2] >= int(page) - 1]
        if len(tail) == 1:
            identifier, height, source_page = tail[0]
            if source_page == int(page) - 1 and int(room) > height:
                candidates.add(identifier)
    blocks, deferred = [], None
    for block in document['blocks']:
        if block['t'] == 'RawBlock':
            tex = block['c'][1]
            if tex.startswith(r'\ArchiveColumnPhotos'):
                ids = re.findall(r'\\ArchiveMontageImage\{(\d+-\d+)\}', tex)
                if len(ids) == 1 and ids[0] in candidates:
                    deferred = block
                    continue
            if deferred and tex == r'\ArchiveEnd':
                blocks.append(deferred)
                deferred = None
        blocks.append(block)
    if blocks != document['blocks']:
        return dict(document, blocks=blocks)


def regroup(posts, articles, images_dir, metadata, aux):
    from export_pdf import prepare_document

    groups = photo_plan(aux, articles)
    if not groups:
        return None
    document, revised = prepare_document(posts, 'carnet', images_dir, photo_groups=groups)
    document['meta'].update(metadata)
    document['blocks'] = [block for article in revised for block in article]
    return document


def sheet_trials(blocks, aux, pagination, tried=()):
    labels = aux.read_text()
    rooms = {int(month): int(room) for month, room, page in re.findall(
        r'\\newlabel\{archive-room-(\d+)\}\{\{(\d+)\}\{(\d+)\}', labels)
        if int(month) in pagination and int(page) == pagination[int(month)]['end']}
    heights = printed_heights(labels)
    trials = {}
    for index in reversed(range(len(blocks))):
        sheet = blocks[index]
        if index in tried or not isinstance(sheet, PhotoSheet) or sheet.month in trials:
            continue
        sizes = {6: (3, 3), 7: (2, 2, 1, 2), 8: (2, 2, 2, 2), 9: (2, 2, 3, 2)}.get(len(sheet.ids))
        if sizes and sheet.month in pagination and all(i in heights for i in sheet.ids) and (
            len(sheet.ids) in (6, 8) or (not tried and rooms.get(sheet.month, 0) > min(heights[i] for i in sheet.ids))
        ):
            trials[sheet.month] = index, PhotoSheet(sheet.records, sizes=sizes)
    return trials


def printed_heights(labels):
    return {i: int(h) for i, h in re.findall(r'\\newlabel\{archive-photo-(\d+-\d+)\}\{\{(\d+)\}', labels)}


def printed_pages(labels):
    return {i: int(page) for i, page in re.findall(
        r'\\newlabel\{archive-photo-(\d+-\d+)\}\{\{\d+\}\{(\d+)\}', labels)}


def sheet_neighbors(blocks, trials, pages):
    neighbors = {}
    for index, block in enumerate(blocks):
        if not isinstance(block, ColumnPhoto):
            continue
        identifier = block.record[0]['c'][0][0]
        month = int(identifier.split('-')[0])
        if month in trials and len(trials[month][1].ids) == 8 and identifier in pages:
            distance = abs(pages[identifier] - pages[trials[month][1].ids[0]])
            if distance <= 1 and (month not in neighbors or distance < neighbors[month][0]):
                neighbors[month] = distance, index, identifier
    return neighbors
