import requests
import json
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import re
import logging
from dotenv import load_dotenv
from datetime import datetime
import os
from diff import compare_data
load_dotenv()

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger(__name__)

class HCMUTMoodleLogin:
    def __init__(self, username, password):
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
        })

        # URLs
        self.cas_login_url = "https://sso.hcmut.edu.vn/cas/login"
        self.service_url = "https://lms.hcmut.edu.vn/login/index.php?authCAS=CAS"
        self.moodle_base = "https://lms.hcmut.edu.vn"

        self.sesskey = None
        self.dashboard_url = None

    def authenticate_cas(self):
        """
        Handle CAS SSO authentication flow.
        Returns True if successful, False otherwise.
        """
        try:
            logger.info("Starting CAS authentication...")

            # Step 1: Get CAS login form with service parameter
            cas_url_with_service = f"{self.cas_login_url}?service={self.service_url}"
            logger.info("Getting login form from: %s", cas_url_with_service)
            response = self.session.get(cas_url_with_service)

            if response.status_code != 200:
                logger.error("Failed to get CAS login form: %s", response.status_code)
                return False

            logger.info("Got CAS login form")

            # Step 2: Parse the login form to extract hidden fields
            soup = BeautifulSoup(response.text, 'html.parser')
            form = soup.find('form')
            if not form:
                logger.error("Could not find login form in page")
                return False

            form_data = {inp.get('name'): inp.get('value', '') for inp in form.find_all('input') if inp.get('name')}
            form_data.update({
                'username': self.username,
                'password': self.password,
                '_eventId': 'submit',
                'submit': 'Login'
            })
            logger.info("Submitting login with username: %s", self.username)

            # Step 3: Submit login form
            login_response = self.session.post(cas_url_with_service, data=form_data, allow_redirects=False)

            # Step 4: Handle redirect back to Moodle
            if login_response.status_code in [302, 303]:
                redirect_url = login_response.headers.get('Location')
                logger.info("CAS redirecting to: %s", redirect_url)

                final_response = self.session.get(redirect_url)
                self.dashboard_url = final_response.url # Store the final URL

                if 'lms.hcmut.edu.vn' in final_response.url and 'login' not in final_response.url:
                    logger.info("CAS authentication successful!")
                    # After successful login, get the session key
                    if self._get_sesskey(final_response.text):
                        return True
                    else:
                        logger.error("Authentication succeeded but could not find sesskey.")
                        return False
                else:
                    logger.error("Authentication failed - not redirected to Moodle dashboard.")
                    logger.info("Current URL: %s", final_response.url)
                    # Check for login errors on the CAS page itself
                    soup = BeautifulSoup(login_response.text, 'html.parser')
                    error_div = soup.find('div', {'id': 'msg', 'class': 'errors'})
                    if error_div:
                        logger.error("CAS Error Message: %s", error_div.text.strip())
                    return False
            else:
                logger.error("Unexpected response from CAS: %s", login_response.status_code)
                return False

        except Exception as e:
            logger.error("CAS authentication error: %s", e, exc_info=True)
            return False

    def _get_sesskey(self, page_html):
        """
        Parses the page HTML to find the Moodle session key (sesskey).
        Moodle often stores this in a JavaScript variable.
        """
        logger.info("Looking for a session key ...")
        match = re.search(r'"sesskey":"([a-zA-Z0-9]+)"', page_html)
        if match:
            self.sesskey = match.group(1)
            logger.info("Found sesskey: %s", self.sesskey)
            return True
        else:
            logger.error("Could not find sesskey in page HTML")
            return False
    def get_course_list(self):
        """
        Get list of enrolled courses using the Moodle AJAX API.
        """
        if not self.sesskey:
            logger.error("Cannot get course list: sesskey is not available")
            return []
        logger.info("Fetching course list via Moodel API...")
        api_url = f"{self.moodle_base}/lib/ajax/service.php?sesskey={self.sesskey}&info=core_course_get_enrolled_courses_by_timeline_classification"
        payload = [
            {
                "index": 0,
                "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
                "args": {
                    "offset": 0,
                    "limit": 0,  # 0 means get all courses
                    "classification": "all",  # Can be "inprogress", "past", "future", "all"
                    "sort": "fullname"
                }
            }
        ]
        ajax_headers = self.session.headers.copy()
        ajax_headers.update({
            'Accept': 'application/json, text/javascript, */*; q=0.01',
            'X-Requested-With': 'XMLHttpRequest'
        })
        try:
            logger.info("POSTing to API: %s", api_url)
            response = self.session.post(api_url, json=payload, headers=ajax_headers)
            response.raise_for_status()
            api_data = response.json()
            if not api_data or not isinstance(api_data, list) or api_data[0].get('error'):
                error_info = api_data[0].get('exception') if api_data else 'Empty response'
                logger.error("API returned an error: %s", error_info)
                return []
            raw_courses = api_data[0]['data']['courses']
            logger.info("API returned %d courses.", len(raw_courses))

            courses = []
            for course in raw_courses:
                courses.append({
                    'id': str(course['id']),
                    'name': course['fullname'],
                    'url': course['viewurl']
                })
            return courses
        except requests.exceptions.RequestException as e:
            logger.error("HTTP Error during API call: %s", e)
            return []
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            logger.error("Failed to parse API response: %s", e)
            logger.debug("Raw response text: %s", response.text)
            return []

    def get_course_content(self, course):
        """
        Scrape the course page for content
        """
        logger.info("Scraping content for course: '%s'", course['name'])
        try:
            response = self.session.get(course['url'])
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')

            course_sections=[]
            all_sections = soup.find_all('li', class_='section')
            if not all_sections:
                logger.warning("Could not find any sections on the page for course '%s'. The page structure might have changed.", course['name'])
                return []
            for section_li in all_sections:
                section_name_tag = section_li.find('h3', class_='sectionname')
                section_name = section_name_tag.get_text(strip=True) if section_name_tag else "Unnamed Section"
                section_id = section_li.get('data-sectionid', 'N/A')

                section_data = {'id': section_id, 'name': section_name, 'modules': []}
                # Find all activities/modules within this section
                activities = section_li.find_all('li', class_=re.compile(r'\bactivity\b'))
                for activity_li in activities:
                    # Extract module name from the 'instancename' span
                    name_span = activity_li.find('span', class_='instancename')
                    hidden_text_span = name_span.find('span', class_='accesshide')
                    hidden_text_span.decompose()
                    module_name = name_span.get_text(strip=True) if name_span else "Unnamed Activity"
                    # Extract URL from the <a> tag
                    link_tag = activity_li.find('a', href=True)
                    module_url = urljoin(self.moodle_base, link_tag['href']) if link_tag else None


                    # Determine module type from the class list (e.g., 'modtype_resource', 'modtype_folder')
                    class_list = activity_li.get('class', [])
                    mod_type = 'unknown'
                    for cls in class_list:
                        if cls.startswith('modtype_'):
                            mod_type = cls.replace('modtype_', '')
                            break

                    # Extract alt content
                    alt_content_div = activity_li.find('div', class_='activity-altcontent')
                    module_alt_content = None
                    if alt_content_div:
                        raw_text = alt_content_div.get_text(separator=' ', strip=True)
                        module_alt_content = ' '.join(raw_text.replace('\xa0', ' ').split())

                    if module_url:
                        section_data['modules'].append({
                            'name': module_name,
                            'url': module_url,
                            'type': mod_type,
                            'alt_content': module_alt_content
                        })

                course_sections.append(section_data)
            logger.info("Found %d sections for course '%s'.", len(course_sections), course['name'])
            return course_sections
        except requests.exceptions.RequestException as e:
            logger.error("HTTP Error scraping course '%s': %s", course['name'], e)
            return []
        except Exception as e:
            logger.error("Failed to parse content for course '%s': %s", course['name'], e, exc_info=True)
            return []

def run_check(username, password, target_course_ids):
    """
    Logs into Moodle, fetches data, saves it, compares with the previous run,
    and returns a list of changes.
    """
    logger.info("--- Starting Moodle check ---")
    moodle = HCMUTMoodleLogin(username, password)
    if not moodle.authenticate_cas():
        logger.error("Authentication failed. Aborting check.")
        return []

    courses = moodle.get_course_list()
    if not courses:
        logger.error("Could not retrieve course list. Aborting check.")
        return []

    # Fetch fresh data for target courses
    all_courses_with_content = []
    for course in courses:
        if course['id'] in target_course_ids:
            logger.info("Processing target course: %s (ID: %s)", course['name'], course['id'])
            content = moodle.get_course_content(course)
            course_with_content = course.copy()
            course_with_content['content'] = content
            all_courses_with_content.append(course_with_content)

    if not all_courses_with_content:
        logger.warning("Could not find any of the target courses (%s) in your enrolled list.", target_course_ids)
        return []

    # --- SAVE AND COMPARE LOGIC ---
    output_dir = "course_data"
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    os.makedirs(output_dir, exist_ok=True)
    filename = os.path.join(output_dir, f"courses_{timestamp}.json")

    try:
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(all_courses_with_content, f, indent=2, ensure_ascii=False)
        logger.info("Latest course data saved to '%s'", filename)
    except IOError as e:
        logger.error("Error saving file: %s", e)
        return []

    # --- DIFF CHECKING ---
    try:
        data_files = sorted([os.path.join(output_dir, f) for f in os.listdir(output_dir) if f.endswith('.json') and f != os.path.basename(filename)])
    except FileNotFoundError:
        data_files = []

    if len(data_files) < 2:
        logger.info("Not enough data to compare. Need at least two snapshots. This is the first run.")
        return [] # Return empty list, no changes to report
    else:
        previous_file_path = data_files[-2]
        logger.info("Comparing new data with the most recent snapshot: '%s'", os.path.basename(previous_file_path))
        try:
            with open(previous_file_path, 'r', encoding='utf-8') as f:
                old_data = json.load(f)
            new_data = all_courses_with_content
            changes_found = compare_data(old_data, new_data)
            return changes_found
        except (json.JSONDecodeError, FileNotFoundError, IndexError) as e:
            logger.error("Could not read or parse previous data file. Error: %s", e)
            return []

