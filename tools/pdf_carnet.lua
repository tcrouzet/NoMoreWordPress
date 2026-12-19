local M = {}
local line_attribute = luatexbase.new_attribute("archive_line")
local photo_attribute = luatexbase.new_attribute("archive_photo")
local day_attribute = luatexbase.new_attribute("archive_day")
local heading_attribute = luatexbase.new_attribute("archive_heading")
local separator_attribute = luatexbase.new_attribute("archive_separator")
local hlist = node.id("hlist")
local vlist = node.id("vlist")
local glue = node.id("glue")
local kern = node.id("kern")
local rule = node.id("rule")
local glyph = node.id("glyph")
local disc = node.id("disc")
local serial = 0
local image_rule
local baseline_glue
for subtype, name in pairs(node.subtypes("glue")) do
    if name == "baselineskip" then baseline_glue = subtype end
end
for subtype, name in pairs(node.subtypes("rule")) do
    if name == "image" then image_rule = subtype end
end

function M.photo_count(head)
    local count = 0
    if not head then return count end
    for item in node.traverse(head) do
        if item.id == rule and item.subtype == image_rule then
            count = count + 1
        elseif item.id == hlist or item.id == vlist then
            count = count + M.photo_count(item.head)
        end
    end
    return count
end

function M.page_photos(partial)
    return M.photo_count(tex.lists.page_head) + M.photo_count(tex.lists.contrib_head)
        + M.photo_count(partial and partial.head)
end

tex.sprint("\\attributedef\\ArchivePhotoAttribute=" .. photo_attribute .. "\\relax")
tex.sprint("\\attributedef\\ArchiveDayAttribute=" .. day_attribute .. "\\relax")
tex.sprint("\\attributedef\\ArchiveHeadingAttribute=" .. heading_attribute .. "\\relax")
tex.sprint("\\attributedef\\ArchiveSeparatorAttribute=" .. separator_attribute .. "\\relax")

luatexbase.add_to_callback("pre_linebreak_filter", function(head)
    local limit = math.min(tex.hsize, tex.dimen.linewidth) - math.max(0, tex.parindent)
    local current = head
    while current do
        if current.id == glyph then
            local first = current
            repeat current = current.next
            until not current or (current.id ~= glyph and current.id ~= kern and current.id ~= disc)
            if node.dimensions(first, current) > limit then
                local item = first.next
                while item and item ~= current do
                    if item.id == glyph and item.width > 0 then
                        local break_point = node.new("penalty")
                        break_point.penalty = 1000
                        head = node.insert_before(head, item, break_point)
                    end
                    item = item.next
                end
            end
        else
            current = current.next
        end
    end
    return head
end, "archive.carnet.longwords")

luatexbase.add_to_callback("post_linebreak_filter", function(head)
    if tex.skip.baselineskip.width == tex.sp("13.5bp") and tex.getattribute(heading_attribute) ~= 1 then
        local first_line = false
        for item in node.traverse(head) do
            if item.id == hlist then first_line = true end
            if first_line and item.id == glue and item.subtype == baseline_glue then
                item.shrink = tex.sp("1pt")
            end
        end
    end
    for line in node.traverse_id(hlist, head) do
        serial = serial + 1
        node.set_attribute(line, line_attribute, serial)
    end
    return head
end, "archive.carnet.lines")

local function height(item)
    if item.id == hlist or item.id == vlist or item.id == rule then
        return item.height + item.depth
    elseif item.id == glue then
        return item.width
    elseif item.id == kern then
        return item.kern
    end
    return 0
end

function M.center_separators(head)
    local first = head
    while first and first.id ~= hlist and first.id ~= vlist do first = first.next end
    if first and node.has_attribute(first, separator_attribute) then
        for item in node.traverse(head) do
            if item == first then break end
            if item.id == glue then
                item.width, item.stretch, item.shrink = 0, 0, 0
            elseif item.id == kern then
                item.kern = 0
            end
        end
    end
    local position, previous, separator = 0, nil, nil
    for item in node.traverse(head) do
        if item.id == hlist or item.id == vlist then
            if node.has_attribute(item, separator_attribute) then
                separator = {box = item, top = position, before = previous}
            else
                if separator and separator.before then
                    for frame in node.traverse_id(vlist, separator.box.head) do
                        if frame.head and frame.head.id == kern then
                            frame.head.kern = (separator.before + position) / 2 - separator.top - tex.sp(".2pt")
                            frame.glue_set = 0
                        end
                    end
                end
                separator = nil
                previous = position + item.height + item.depth
                M.center_separators(item.head)
            end
        end
        position = position + height(item)
    end
end

function M.take_photos(box)
    local identifiers, seen, total = {}, {}, 0
    local item = box.head
    while item do
        local following = item.next
        local identifier = node.has_attribute(item, photo_attribute)
        if identifier then
            if not seen[identifier] then
                identifiers[#identifiers + 1] = identifier
                seen[identifier] = true
            end
            total = total + height(item)
            box.head = node.remove(box.head, item, true)
        end
        item = following
    end
    return identifiers, total
end

function M.take_final_photo(box, partial)
    if not box or M.photo_count(partial and partial.head) > 0 then return 0 end
    local count = M.photo_count(box.head)
    if count ~= 1 and count ~= 2 then return 0 end
    if count == 2 then
        local photos = {}
        for item in node.traverse(box.head) do
            local id = node.has_attribute(item, photo_attribute)
            if id then
                photos[id] = true
            elseif next(photos) and (item.id == hlist or item.id == vlist) then
                return 0
            end
        end
        local first = next(photos)
        if not first or not next(photos, first) then return 0 end
    end
    local identifiers, total = M.take_photos(box)
    tex.count.ArchiveSecondPhotoId = identifiers[2] or 0
    tex.dimen.ArchiveFinalPhotoHeight = total
    return identifiers[1] or 0
end

function M.defer_photos(box)
    local identifiers = M.take_photos(box)
    local commands = {}
    for _, identifier in ipairs(identifiers) do
        commands[#commands + 1] = "\\ArchiveDeferPhoto{" .. identifier .. "}"
    end
    tex.sprint("\\def\\ArchiveDeferredPhotos{" .. table.concat(commands) .. "}")
end

function M.check_column_tail(box, month, page, side, grid)
    if not box or month == 0 then return end
    local position, bottom = 0, 0
    for item in node.traverse(box.head) do
        position = position + height(item)
        if item.id == hlist or item.id == vlist or item.id == rule then bottom = position end
    end
    local lines = math.floor((box.height - bottom) / grid)
    if lines >= 4 then
        texio.write_nl("log", string.format("archive-gap:%d:%d:%s:%d", month, page, side, lines))
    end
end

function M.align_last_photo(box)
    if not box then return end
    local total, bottom, photo = 0, 0, nil
    local last
    for item in node.traverse(box.head) do
        total = total + height(item)
        if item.id == hlist then
            photo = node.has_attribute(item, photo_attribute)
            bottom, last = total, item
        end
    end
    if not photo or box.height - bottom <= tex.sp("1pt") then return end
    while last.prev and node.has_attribute(last.prev, photo_attribute) == photo do
        last = last.prev
    end
    local space = node.new(glue)
    space.width = box.height - bottom
    box.head = node.insert_before(box.head, last, space)
    -- Le retrait fixe absorbe l'etirement de la colonne.
    box.glue_set = 0
end

function M.pack(original, left, right, room, partial)
    if not original or not left or not right then return end
    local fixed_photos = M.photo_count(partial and partial.head)
    if fixed_photos > 0 and fixed_photos + M.photo_count(original.head) > 9 then return end
    local last_line, last_photo, left_height = nil, nil, 0
    local last_box_height = 0
    for item in node.traverse(left.head) do
        left_height = left_height + height(item)
        if item.id == hlist then
            last_box_height = left_height
            last_line = node.has_attribute(item, line_attribute)
            last_photo = node.has_attribute(item, photo_attribute)
        end
    end
    if not last_line then return end
    local photo_id, day = last_photo, nil
    if not photo_id then
        for item in node.traverse(right.head) do
            if item.id == hlist then
                photo_id = node.has_attribute(item, photo_attribute)
                if photo_id then break end
            end
        end
    end
    if not photo_id then return end
    local photo
    for item in node.traverse(original.head) do
        if item.id == hlist and node.has_attribute(item, photo_attribute) == photo_id then
            photo = item
            break
        end
    end
    if not photo then return end
    day = node.has_attribute(photo, day_attribute)
    if not day then return end
    local first, last = photo, photo
    while first.prev and node.has_attribute(first.prev, photo_attribute) == photo_id do
        first = first.prev
    end
    while last.next and node.has_attribute(last.next, photo_attribute) == photo_id do
        last = last.next
    end
    if last_photo then
        if room - last_box_height > tex.sp("1pt") then
            local space = node.new(glue)
            space.width = room - last_box_height
            node.set_attribute(space, photo_attribute, photo_id)
            node.set_attribute(space, day_attribute, day)
            original.head = node.insert_before(original.head, first, space)
        end
        return
    end
    local photo_height, item = 0, first
    while item do
        photo_height = photo_height + height(item)
        if item == last then break end
        item = item.next
    end
    local position, text_lines, anchor, anchor_height = 0, 0, nil, 0
    for current in node.traverse(original.head) do
        if current == first then break end
        position = position + height(current)
        if current.id == hlist then
            if node.has_attribute(current, photo_attribute) then
                text_lines, anchor = 0, nil
            elseif node.has_attribute(current, heading_attribute) then
                text_lines = 0
            elseif node.has_attribute(current, line_attribute) then
                text_lines = text_lines + 1
                -- Garder deux lignes de texte avec le titre, même s'il est sur plusieurs lignes.
                if text_lines >= 2 and current.next ~= first and position + photo_height <= room then
                    anchor, anchor_height = current, position
                end
            end
            if node.has_attribute(current, line_attribute) == last_line then break end
        end
    end
    if not anchor or room - left_height <= room - anchor_height - photo_height + tex.sp("1pt") then return end
    local before, after = first.prev, last.next
    if before then before.next = after else original.head = after end
    if after then after.prev = before end
    local following = anchor.next
    local space = node.new(glue)
    space.width = math.max(0, room - anchor_height - photo_height)
    node.set_attribute(space, photo_attribute, photo_id)
    node.set_attribute(space, day_attribute, day)
    anchor.next, space.prev = space, anchor
    space.next, first.prev = first, space
    last.next = following
    if following then following.prev = last end
end

return M
