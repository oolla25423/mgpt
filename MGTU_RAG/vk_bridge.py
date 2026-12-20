"""Диагностика локального ответа и изолированный тест ВК по списку участников."""
from contextlib import closing
from core import storage as st,engine
from pathlib import Path
import os,json,argparse,re,datetime
from ops import profile

def eligible(msg,allowed):
    peer=msg.get('peer_id',0)
    return (msg.get('out',0)==0 and peer==msg.get('from_id') and peer in allowed and
            0<peer<2_000_000_000 and 0<len(msg.get('text','').strip())<=1800 and
            0<msg.get('id',0)<2_147_483_647 and not msg.get('attachments') and not msg.get('fwd_messages'))

def answer(index,text):
    dt=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5))).isoformat(timespec='minutes')
    r=index.answer(dict(question=text,given='',as_of=dt))
    if (r['invalid_refs'] or r['action'] not in ('ответ','отказ','уточнение','частичный ответ','конфликт','вне темы')
        or (r['action'] not in ('отказ','уточнение','вне темы') and not r['citations'])):
        return 'Не удалось подтвердить ответ. Уточните вопрос или обратитесь к первоисточнику.'
    refs=[' · '.join([cid,index.docs[cid]['source'],index.docs[cid]['place']]) for cid in dict.fromkeys(r['citations'])]
    result='\n'.join([r['answer']]+refs)
    return result if len(result)<=3500 else 'Ответ слишком длинный. Уточните, какая часть вопроса важнее.'

def main(a):
    st.check(re.fullmatch('[a-zA-Z0-9_-]{1,48}',a.project) and a.project.lower() not in ('demo','main'),'Создайте отдельный проект только с открытым корпусом')
    home=st.ROOT/'work'/a.project
    st.check((home/'lab.sqlite').exists(),'Сначала подготовьте публичный индекс')
    with closing(st.connect(home)) as db:
        st.check(not st.one(db,'select count(*) from questions'),'Нужен изолированный проект без вопросов и ключей')
        cfg=engine.config(db,**profile(a.profile))
        st.check(cfg['snapshot']==a.snapshot,'Снимок не совпадает')
        index=engine.Index(db,cfg)
        if not a.live:return print(answer(index,a.question))
        import vk_api
        from vk_api.bot_longpoll import VkBotLongPoll,VkBotEventType
        allow=set(map(int,os.environ['VK_ALLOWED_USERS'].split(',')))
        group=int(os.environ['VK_GROUP_ID'])
        client=vk_api.VkApi(token=os.environ['VK_GROUP_TOKEN'])
        api=client.get_api()
        done=set()
        for event in VkBotLongPoll(client,group).listen():
            if event.type!=VkBotEventType.MESSAGE_NEW or event.group_id!=group:continue
            msg=event.message
            if not msg or not eligible(msg,allow):continue
            key=(msg.peer_id,msg.id)
            if key in done:continue
            text=answer(index,msg.text.strip())
            api.messages.send(peer_id=msg.peer_id,random_id=msg.id,message=text)
            done.add(key)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--project',default='public_vk');p.add_argument('--snapshot',required=True)
    p.add_argument('--profile',default='profiles/baseline.json')
    p.add_argument('--question',default='Где найти расписание?')
    p.add_argument('--live',action='store_true')
    a=p.parse_args()
    try:main(a)
    except Exception as e:
        if not a.live:raise
        raise SystemExit('Остановка канала ВК. Тип ошибки '+type(e).__name__+'. Проверьте конфигурацию локально.')
