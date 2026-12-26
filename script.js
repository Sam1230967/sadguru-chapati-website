
const WA='917020494844';
function sendWhatsApp(message){window.open('https://wa.me/'+WA+'?text='+encodeURIComponent(message),'_blank')}
document.addEventListener('DOMContentLoaded',()=>{
 const menu=document.querySelector('.menu'),links=document.querySelector('.links');
 if(menu)menu.addEventListener('click',()=>links.classList.toggle('show'));
 document.querySelectorAll('[data-wa]').forEach(b=>b.addEventListener('click',()=>sendWhatsApp(b.dataset.wa||'Hello Sadguru Chapati Center, I would like to make an enquiry.')));
 const form=document.querySelector('#enquiry');if(form)form.addEventListener('submit',e=>{e.preventDefault();const d=new FormData(form);sendWhatsApp('Website enquiry from '+d.get('name')+'. Phone: '+d.get('phone')+'. Requirement: '+d.get('message'));});
});
