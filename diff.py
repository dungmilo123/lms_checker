def compare_data(old_data, new_data):
    """
    Compares two lists of course data and returns a list of human-readable changes.

    Args:
        old_data (list): The older list of course data.
        new_data (list): The newer list of course data.

    Returns:
        list: A list of strings, where each string describes a change.
    """
    changes = []

    old_courses_map = {course['id']: course for course in old_data}
    new_courses_map = {course['id']: course for course in new_data}

    old_ids = set(old_courses_map.keys())
    new_ids = set(new_courses_map.keys())

    for course_id in new_ids - old_ids:
        course_name = new_courses_map[course_id]['name']
        changes.append(f"ADDED Course: '{course_name}' (ID: {course_id})")

    for course_id in old_ids - new_ids:
        course_name = old_courses_map[course_id]['name']
        changes.append(f"REMOVED Course: '{course_name}' (ID: {course_id})")

    for course_id in old_ids.intersection(new_ids):
        old_course = old_courses_map[course_id]
        new_course = new_courses_map[course_id]
        # --- Compare sections within the course ---
        old_sections_map = {section['id']: section for section in old_course.get('content', [])}
        new_sections_map = {section['id']: section for section in new_course.get('content', [])}

        old_sec_ids = set(old_sections_map.keys())
        new_sec_ids = set(new_sections_map.keys())

        # Check for added sections
        for sec_id in new_sec_ids - old_sec_ids:
            sec_name = new_sections_map[sec_id]['name']
            changes.append(f"[{new_course['name']}] -> ADDED Section: '{sec_name}'")

        # Check for removed sections
        for sec_id in old_sec_ids - new_sec_ids:
            sec_name = old_sections_map[sec_id]['name']
            changes.append(f"[{new_course['name']}] -> REMOVED Section: '{sec_name}'")

        # Check for modifications in common sections
        for sec_id in old_sec_ids.intersection(new_sec_ids):
            old_section = old_sections_map[sec_id]
            new_section = new_sections_map[sec_id]

            if old_section['name'] != new_section['name']:
                 changes.append(f"[{new_course['name']}] -> RENAMED Section: From '{old_section['name']}' to '{new_section['name']}'")

            # --- Compare modules within the section ---
            # Using module URL as a unique key since modules don't have stable IDs
            old_modules_map = {module['url']: module for module in old_section.get('modules', [])}
            new_modules_map = {module['url']: module for module in new_section.get('modules', [])}

            old_mod_urls = set(old_modules_map.keys())
            new_mod_urls = set(new_modules_map.keys())

            # Check for added modules
            for url in new_mod_urls - old_mod_urls:
                module_name = new_modules_map[url]['name']
                changes.append(f"[{new_course['name']}][{new_section['name']}] -> ADDED Module: '{module_name}'")

            # Check for removed modules
            for url in old_mod_urls - new_mod_urls:
                module_name = old_modules_map[url]['name']
                changes.append(f"[{new_course['name']}][{new_section['name']}] -> REMOVED Module: '{module_name}'")

            # Check for modifications in common modules (by URL)
            for url in old_mod_urls.intersection(new_mod_urls):
                old_module = old_modules_map[url]
                new_module = new_modules_map[url]

                # Check if module name changed
                if old_module['name'] != new_module['name']:
                    changes.append(f"[{new_course['name']}][{new_section['name']}] -> RENAMED Module: From '{old_module['name']}' to '{new_module['name']}'")

                # Check if alt_content changed
                if old_module['alt_content'] != new_module['alt_content']:
                    changes.append(f"[{new_course['name']}][{new_section['name']}] -> UPDATED Content for Module: '{new_module['name']}'")

    return changes


if __name__ == "__main__":
    compare_data(old_data, new_data)