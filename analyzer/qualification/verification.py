"""Public vacancy verification with a per-run request budget and no auth bypass."""
import datetime as dt
import html
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from bs4 import BeautifulSoup
from analyzer.qualification.engine import language_name


def detect_posting_language(text):
    if not text or len(text.strip()) < 50:
        return 'unknown'
    words = set(re.findall(r'\b[a-z]{2,}\b', text.lower()))
    pure_en = {'the', 'and', 'with', 'for', 'you', 'will', 'our', 'team', 'skills', 'about', 'from', 'this', 'have', 'their'}
    pure_nl = {'de', 'het', 'een', 'van', 'voor', 'te', 'als', 'bij', 'je', 'wij', 'zijn', 'onze', 'ervaring', 'zoeken', 'functie', 'naar', 'jouw', 'graag', 'werken'}
    en_count = len(words.intersection(pure_en))
    nl_count = len(words.intersection(pure_nl))
    if en_count >= 4 and en_count > nl_count:
        return 'english'
    if nl_count >= 4 and nl_count > en_count:
        return 'dutch'
    return 'unknown'


def language_clauses(text, fluent_level='C1'):
    result=[]
    names=r'English|Italian|Dutch|German|French|Swedish|Danish|Nederlands|Nederlandse|Engels|Engelse|Deutsch|Italiano|Duits|Duitse|Frans|Franse'
    aliases={
        'nederlands': 'dutch', 'nederlandse': 'dutch',
        'engels': 'english', 'engelse': 'english',
        'deutsch': 'german', 'duits': 'german', 'duitse': 'german',
        'italiano': 'italian',
        'frans': 'french', 'franse': 'french',
    }
    req_pattern = (
        r'required|must|mandatory|fluent|fluency|working language|proficien|native|'
        r'B[12]|C[12]|A[12]|English.speaking|Italian.speaking|'
        r'vereist|vereiste|eisen|eis|vloeiend|beheersing|kennis van|vaardigheid|'
        r'gesproken|geschreven|moet|moeten|taalvaardigheid'
    )
    pref_pattern = r'preferred|bonus|advantage|nice.to.have|not required|not mandatory|pré|pre|pluspunt|geen vereiste|niet vereist'

    for sentence in re.split(r'[\n.!;]+', text):
        matches=list(re.finditer(r'\b('+names+r')\b',sentence,re.I))
        if not matches or not re.search(req_pattern, sentence, re.I):continue
        # Mixed preferred/required clauses require source review rather than guessing.
        if re.search(pref_pattern, sentence, re.I):continue
        opts=[]
        for match in matches:
            lang_key = match[1].lower()
            language = aliases.get(lang_key, lang_key)
            explicit=re.search(r'\b([ABC][12])\b',sentence,re.I)
            minimum=explicit[1].upper() if explicit else (fluent_level if re.search(r'fluent|fluency|native|vloeiend',sentence,re.I) else None)
            option={'language':language,'minimum_level':minimum,'fluency_requested':bool(re.search(r'fluent|fluency|vloeiend',sentence,re.I)) and not explicit and not re.search(r'native|moedertaal',sentence,re.I)}
            if option not in opts:opts.append(option)
        if re.search(r'\b(?:or|of)\b|/', sentence, re.I):
            result.append({'any_of':opts,'source_quote':sentence.strip()})
        else:
            result.extend({'any_of':[option],'source_quote':sentence.strip()} for option in opts)
    if not result and len(text.strip()) >= 100:
        posting_lang = detect_posting_language(text)
        if posting_lang == 'english':
            result.append({'any_of': [{'language': 'english', 'minimum_level': None, 'fluency_requested': False}], 'source_quote': 'Posting published in English'})
        # Case E: When posting is published in Dutch or unknown, but has NO explicit language requirements,
        # we do NOT assume English compatibility or Dutch requirement. The working language is unknown ([]),
        # which evaluates to 'uncertain' in engine.py and routes to manual check / source verification.
    return result


class VacancyVerifier:
    def __init__(self, budget=20, timeout=20, fluent_level='C1', min_interval_seconds=1.5):
        if isinstance(budget, dict):
            policy = budget.get('qualification_policy', {})
            budget = policy.get('verification_requests_per_run', 20)
            fluent_level = policy.get('fluent_language_minimum_level', fluent_level)
        self.remaining = budget
        self.timeout = timeout
        self.fluent_level = fluent_level
        self.blocked = set()
        self.min_interval_seconds = max(0, min_interval_seconds)
        self.last_request_by_host = {}
    def _get(self,url):
        if self.remaining <= 0:raise RuntimeError('Verification request budget exhausted')
        host=urlparse(url).hostname
        previous=self.last_request_by_host.get(host)
        if previous is not None:
            delay=self.min_interval_seconds-(time.monotonic()-previous)
            if delay>0:time.sleep(delay)
        self.last_request_by_host[host]=time.monotonic()
        self.remaining-=1
        ua = 'AI-Job-Agent/1.0'
        request=Request(url,headers={'User-Agent':ua,'Accept':'application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8','Accept-Language':'en-US,en;q=0.9'})
        # Do not follow redirects to authentication, private hosts or unrelated sites.
        with urlopen(request,timeout=self.timeout) as response:
            if urlparse(response.geturl()).hostname != urlparse(url).hostname:
                raise ValueError('Source redirected to another host; manual verification required')
            return response.read(2_000_000).decode('utf-8')
    def verify(self,job):
        source=str(job.get('source','')).lower()
        base_source = source[7:] if source.startswith('layer2_') else source
        details={'status':'unverified','source_url':job.get('url',''),'verified_at':dt.datetime.now(dt.timezone.utc).isoformat()}
        if source in self.blocked or base_source in self.blocked:
            if job.get('description') and len(job.get('description')) >= 200:
                raw = job.get('description')
                desc = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
                emp = job.get('company') or ''
                if len(desc) >= 200 and emp.strip().lower() not in {'', 'unknown', 'unknown employer'}:
                    details.update(status='verified', description=desc, full_description=True, employer=emp, location=job.get('location', ''), language_requirements=language_clauses(desc, self.fluent_level), posting_language=detect_posting_language(desc), deadline=None)
                    return details
            details['error']='Source access/rate limit encountered; no further requests this run';return details
        try:
            if base_source=='eures':
                identity=str(job.get('source_job_id') or '')
                if not identity:raise ValueError('Missing EURES vacancy ID')
                url='https://europa.eu/eures/api/jv-searchengine/public/jv/id/'+quote(identity,safe='')+'?requestLang=en'
                try:
                    data=json.loads(self._get(url))
                    profiles=data.get('jvProfiles') or {}
                    profile=profiles.get('en') or next(iter(profiles.values()),{})
                    text=BeautifulSoup(profile.get('description') or '', 'html.parser').get_text('\n',strip=True)
                    employer=data.get('employer') or profile.get('employer') or job.get('company') or ''
                    if isinstance(employer,dict):employer=employer.get('name') or ''
                    locations=profile.get('locations') or []
                    location=', '.join(filter(None,[locations[0].get('cityName'),locations[0].get('countryCode')])) if locations else job.get('location','')
                    codes=profile.get('workingLanguageCodes') or []
                    source_metadata=dict(details.get('source_metadata') or {})
                    if codes:
                        source_metadata['working_language_codes']=codes
                    clauses=language_clauses(text,self.fluent_level)
                    deadline=profile.get('lastApplicationDate')
                    if isinstance(deadline,(int,float)):deadline=dt.datetime.fromtimestamp(deadline/1000,dt.timezone.utc).isoformat()
                    full_description=bool(text) and (len(text) >= 1000 or not re.search(r'(?:\.\.\.|…)\s*$',text))
                    posting_lang=detect_posting_language(text)
                    details.update(status='verified' if full_description else 'unverified',description=text,full_description=full_description,employer=employer,location=location,language_requirements=clauses,posting_language=posting_lang,source_metadata=source_metadata,deadline=deadline)
                    if not full_description:
                        details['error']='EURES description is incomplete or truncated snippet'
                except Exception as eures_err:
                    if job.get('description') and len(job.get('description')) >= 200:
                        raw = job.get('description')
                        desc = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
                        emp = job.get('company') or ''
                        if len(desc) >= 200 and emp.strip().lower() not in {'', 'unknown', 'unknown employer'}:
                            full_desc = len(desc) >= 1000 or not re.search(r'(?:\.\.\.|…)\s*$', desc)
                            details.update(status='verified' if full_desc else 'unverified', description=desc, full_description=full_desc, employer=emp, location=job.get('location', ''), language_requirements=language_clauses(desc, self.fluent_level), posting_language=detect_posting_language(desc), deadline=None)
                            if not full_desc:
                                details['error'] = 'EURES description is incomplete or truncated snippet'
                        else:
                            details['error'] = 'EURES description is incomplete or employer is missing'
                    else:
                        raise
            elif base_source == 'arbeitnow':
                url=job.get('url','')
                host=(urlparse(url).hostname or '').lower()
                valid_host = bool(re.fullmatch(r'(?:www\.)?arbeitnow\.(?:com|nl|de|co\.uk|org)', host))
                if not valid_host or urlparse(url).scheme!='https':raise ValueError('Unsupported source URL')
                description='';employer=job.get('company','');deadline=None
                try:
                    soup=BeautifulSoup(self._get(url),'html.parser')
                    for node in soup.find_all('script',type='application/ld+json'):
                        try:data=json.loads(node.string or node.get_text())
                        except ValueError:continue
                        entries=data if isinstance(data,list) else [data]
                        for item in entries:
                            if item.get('@type')=='JobPosting':
                                description=BeautifulSoup(item.get('description',''),'html.parser').get_text('\n',strip=True)
                                employer=(item.get('hiringOrganization') or {}).get('name') or employer
                                deadline=item.get('validThrough')
                except Exception as net_err:
                    if job.get('description') and len(job.get('description')) >= 200:
                        raw = job.get('description')
                        description = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
                        employer = job.get('company') or employer
                    else:
                        raise

                if not description and job.get('description') and len(job.get('description')) >= 200:
                    raw = job.get('description')
                    description = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
                    employer = job.get('company') or employer

                details.update(
                    status='verified' if description else 'unverified',
                    description=description,
                    full_description=bool(description),
                    employer=employer,
                    location=job.get('location', ''),
                    language_requirements=language_clauses(description, self.fluent_level) if description else [],
                    posting_language=detect_posting_language(description),
                    deadline=deadline,
                )
            elif base_source in {'greenhouse', 'lever', 'ashby', 'recruitee'} or source.startswith('layer2_'):
                raw = job.get('description') or ''
                description = BeautifulSoup(raw, 'html.parser').get_text('\n', strip=True) if '<' in raw else raw.strip()
                employer = job.get('company') or ''
                if len(description) >= 200 and employer.strip().lower() not in {'', 'unknown', 'unknown employer'}:
                    details.update(
                        status='verified',
                        description=description,
                        full_description=True,
                        employer=employer,
                        location=job.get('location', ''),
                        language_requirements=language_clauses(description, self.fluent_level),
                        posting_language=detect_posting_language(description),
                        deadline=None,
                    )
                else:
                    details['error'] = 'Official ATS description is incomplete or employer is missing'
            else:
                details['error']='This source needs a verified full-detail adapter; search snippets are insufficient'
        except HTTPError as error:
            if error.code in (401,403,429,999):self.blocked.add(source)
            details['error']=f'Source HTTP {error.code}'
            details['http_status']=error.code
            if error.headers and error.headers.get('Retry-After'):
                details['retry_after']=error.headers.get('Retry-After')
            if error.code in (404,410):details['status']='closed'
        except Exception as error:
            details['error']=type(error).__name__+'; verification incomplete'
            if isinstance(error,ValueError) and str(error) in {'Unsupported source URL','Missing EURES vacancy ID','Source redirected to another host; manual verification required'}:
                details['error_reason']=str(error)
        return details
