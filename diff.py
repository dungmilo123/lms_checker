import difflib

def generate_text_diff(old_text, new_text):
    """
    Generates a human-readable, line-by-line text difference.
    Returns a string formatted for Discord's markdown.
    """
    old_text = old_text or ""
    new_text = new_text or ""

    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()

    differ = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile='Old Content',
        tofile='New Content',
        lineterm=''
    )

    diff_lines = list(differ)


    if not diff_lines or len(diff_lines) <= 2:
        return None

    formatted_diff = "```diff\n" + "\n".join(diff_lines[2:]) + "\n```"

    if len(formatted_diff) > 1000:
        truncated_diff = "```diff\n" + "\n".join(diff_lines[2:])[:950] + "\n... (diff truncated)\n```"
        return truncated_diff

    return formatted_diff

def compare_data(old_data, new_data):
    """
    Compares two lists of course data and returns a list of human-readable changes.
    """
    changes = []

    old_courses_map = {course['id']: course for course in old_data}
    new_courses_map = {course['id']: course for course in new_data}

    old_ids = set(old_courses_map.keys())
    new_ids = set(new_courses_map.keys())

    for course_id in new_ids - old_ids:
        course = new_courses_map[course_id]
        changes.append(f"ADDED Course: '[{course['name']}]({course['url']})' (ID: {course_id})")

    for course_id in old_ids - new_ids:
        course_name = old_courses_map[course_id]['name']
        changes.append(f"REMOVED Course: '{course_name}' (ID: {course_id})")

    for course_id in old_ids.intersection(new_ids):
        old_course = old_courses_map[course_id]
        new_course = new_courses_map[course_id]

        course_link = f"[{new_course['name']}]({new_course['url']})"
        old_sections_map = {section['id']: section for section in old_course.get('content', [])}
        new_sections_map = {section['id']: section for section in new_course.get('content', [])}
        old_sec_ids = set(old_sections_map.keys())
        new_sec_ids = set(new_sections_map.keys())

        for sec_id in new_sec_ids - old_sec_ids:
            sec_name = new_sections_map[sec_id]['name']
            changes.append(f"{course_link} -> ADDED Section: '{sec_name}'")

        for sec_id in old_sec_ids - new_sec_ids:
            sec_name = old_sections_map[sec_id]['name']
            changes.append(f"{course_link} -> REMOVED Section: '{sec_name}'")

        for sec_id in old_sec_ids.intersection(new_sec_ids):
            old_section = old_sections_map[sec_id]
            new_section = new_sections_map[sec_id]

            if old_section['name'] != new_section['name']:
                 changes.append(f"{course_link} -> RENAMED Section: From '{old_section['name']}' to '{new_section['name']}'")

            old_modules_map = {module['url']: module for module in old_section.get('modules', [])}
            new_modules_map = {module['url']: module for module in new_section.get('modules', [])}
            old_mod_urls = set(old_modules_map.keys())
            new_mod_urls = set(new_modules_map.keys())
            section_context = f"{course_link}[{new_section['name']}]"

            for url in new_mod_urls - old_mod_urls:
                module = new_modules_map[url]
                changes.append(f"{section_context} -> ADDED Module: '[{module['name']}]({module['url']})'")

            for url in old_mod_urls - new_mod_urls:
                module_name = old_modules_map[url]['name']
                changes.append(f"{section_context} -> REMOVED Module: '{module_name}'")

            for url in old_mod_urls.intersection(new_mod_urls):
                old_module = old_modules_map[url]
                new_module = new_modules_map[url]
                module_link = f"[{new_module['name']}]({new_module['url']})"

                if old_module['name'] != new_module['name']:
                    changes.append(f"{section_context} -> RENAMED Module:\n```diff\n- {old_module['name']}\n+ {new_module['name']}\n```For: {module_link}")

                if old_module['alt_content'] != new_module['alt_content']:
                    content_diff = generate_text_diff(old_module['alt_content'], new_module['alt_content'])

                    if content_diff:
                        changes.append(f"{section_context} -> UPDATED Content for Module: {module_link}\n{content_diff}")

    return changes