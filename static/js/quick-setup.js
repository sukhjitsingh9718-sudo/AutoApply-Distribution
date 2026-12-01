import { showApp } from './navigation.js';

const split = value => value.split(',').map(v => v.trim()).filter(Boolean);
const panel = document.getElementById('quick-setup');
const get = id => document.getElementById(id);
const fieldMap = {first_name:'quick-name',last_name:'quick-last',email:'quick-email',city:'quick-city',country:'quick-country',phone:'quick-phone',years_experience:'quick-years'};
async function openQuickSetup() {
  get('quick-result').textContent = '';
  get('quick-cancel').textContent = 'Cancel';
  try {
    const response = await fetch('/api/config');
    if (!response.ok) throw new Error('Profile unavailable');
    const config = await response.json();
    const profile = config.profile || {};
    for (const [key,id] of Object.entries(fieldMap)) get(id).value = profile[key] ?? '';
    get('quick-skills').value = (profile.skills || []).join(', ');
    get('quick-titles').value = (config.search_criteria?.job_titles || []).join(', ');
    if (config.search_criteria) {
      get('quick-remote').value = config.search_criteria.remote_scope || 'india';
      get('quick-salary').value = config.search_criteria.salary_min ?? '';
      get('quick-currency').value = config.search_criteria.salary_currency || 'INR';
    }
  } catch {
    get('quick-result').textContent = 'Unable to load existing profile. Retry before saving.';
    return;
  }
  panel.classList.remove('hidden');
  get('quick-name').focus();
}
get('open-quick-setup')?.addEventListener('click', openQuickSetup);
get('settings-quick-setup')?.addEventListener('click', openQuickSetup);
get('quick-cancel').addEventListener('click', () => panel.classList.add('hidden'));
get('quick-setup-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const profile = {};
    for (const [key,id] of Object.entries(fieldMap)) profile[key] = get(id).value.trim();
    profile.years_experience = profile.years_experience === '' ? null : Number(profile.years_experience);
    profile.skills = split(get('quick-skills').value);
    const salary = get('quick-salary').value;
    const scope = get('quick-remote').value;
    const response = await fetch('/api/setup/quick', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile,search_criteria:{job_titles:split(get('quick-titles').value),remote_scope:scope,remote_only:scope!=='any',locations:scope==='india'?['India','Remote']:['Remote'],salary_min:salary===''?null:Number(salary),salary_currency:get('quick-currency').value,strict_salary:salary!=='',allow_unknown_salary:salary==='',require_profile_match:profile.years_experience!==null}})});
    if (!response.ok) throw new Error((await response.json()).error || 'Profile save failed');
    for (const file of Array.from(get('quick-files').files)) {
      const form = new FormData();
      form.append('file', file);
      const upload = await fetch('/api/config/resumes', {method:'POST',body:form});
      if (!upload.ok) throw new Error((await upload.json()).error || 'Resume upload failed; retry this file');
    }
    get('quick-files').value = '';
    get('quick-result').textContent = 'Saved. Dry run and review enabled; scheduling disabled. Review the selected resume before applying.';
    get('quick-cancel').textContent = 'Done';
    showApp();
  } catch (error) {
    get('quick-result').textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

get('refresh-recovery')?.addEventListener('click', async () => {
  const target = get('recovery-queue');
  target.replaceChildren();
  const response = await fetch('/api/bot/recovery');
  if (!response.ok) {target.textContent='Recovery queue unavailable';return;}
  const data = await response.json();
  for (const row of data.checkpoints) {
    const job = JSON.parse(row.job_json);
    const item = document.createElement('section');
    const label = document.createElement('p');
    label.textContent = `${job.title} at ${job.company}: ${row.stage}`;
    item.append(label);
    if (!['confirmed','saved','skipped','applying','submitting'].includes(row.stage)) {
      const checked = document.createElement('input');
      checked.type='checkbox';
      const checkLabel=document.createElement('label');
      checkLabel.append(checked,document.createTextNode(' I checked the employer portal for this application'));
      item.append(checkLabel);
      for (const [decision,text] of [['submitted','Already submitted'],['not_submitted','Not submitted: prepare again'],['skip','Skip']]) {
        const button=document.createElement('button');
        button.type='button';button.className='btn btn-ghost';button.textContent=text;
        button.addEventListener('click', async () => {
          if (!checked.checked) {label.textContent='Check the employer portal and tick the checkbox first';return;}
          const result=await fetch('/api/bot/recovery',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({job_key:row.job_key,decision,portal_checked:true})});
          label.textContent=result.ok?'Resolved. Start discovery to resume with a fresh review.':(await result.json()).error;
          if(result.ok)item.querySelectorAll('button').forEach(b=>b.disabled=true);
        });
        item.append(button);
      }
    }
    target.append(item);
  }
  if(!data.checkpoints.length)target.textContent='No interrupted applications';
});

get('quick-master')?.addEventListener('click', () => {
  panel.classList.add('hidden');
  showApp();
  window.switchScreen('settings');
  const target = get('local-cv-panel');
  target.open = true;
  target.scrollIntoView({behavior:'smooth'});
  get('cv-load').click();
});
