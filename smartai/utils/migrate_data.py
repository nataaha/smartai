import jsonlines as jl
import polars as pl
import pendulum as pdate

test_pl = pl.read_csv('/home/mickie/user_backup.csv')

def get_filename(parts: str ):
    with jl.open('/home/mickie/backup_fs_files.json') as f:
        for upl in f:
            if upl.get('metadata'):
                m = upl.get('metadata')
                if m.get('fileUrl') == parts:
                    filename = m.get('originalname') or upl.get('filename') or ''
                    return filename
            else:
                if upl.get('fileUrl') == parts:
                    filename = upl.get('filename') or ''
                    return filename
         
with jl.open('/home/mickie/events.json') as reader:
    with jl.open('/home/mickie/test_uac_event_out.json', mode='w') as writer:
        i = 0
        for ev in reader:
            for k,v in ev.items():
                if isinstance(v,str) and v.startswith('https://'):
                    parts = v.rsplit('/',1)
                    ev[k] = {
                        'id':parts[-1],
                        'filename': get_filename(parts=v)
                    }
                if isinstance(v,dict):
                    for kf,file in v.items():
                        if isinstance(file,str) and file.startswith('https://'):
                            parts = file.rsplit('/',1)
                            v[kf] = {
                                'id':parts[-1],
                                'filename': get_filename(parts=file)
                            }

                if isinstance(v,list):
                    updated_v = []
                    for n in v:
                        if isinstance(n,dict):
                            if n.get('location'):
                                nlo = n.get('location')
                                if nlo.get('location'):
                                    n['location'] = [{ 'label': l } for l in nlo.get('location').split(',')]
                        updated_v.append(n)        

                    ev[k] = updated_v
            if ev.get('id'):
                ev['profile']['id'] = ev.get('id')
                del ev['id']
            if ev.get('ehlo'):
                del ev['ehlo'] 
            if ev.get('envelope'):
                del ev['envelope'] 
            if ev.get('rejected') or isinstance(ev.get('rejected'),list):
                del ev['rejected']
            if ev.get('envelopeTime'):
                del ev['envelopeTime']
            if ev.get('accepted'):
                del ev['accepted']
            if ev.get('response'):
                del ev['response']
            if ev.get('messageTime'):
                del ev['messageTime']
            if ev.get('messageSize'):
                del ev['messageSize']
            if ev.get('messageId'):
                del ev['messageId']
            if ev.get('tracking'):
                tracking = ev.get('tracking')
                ev['appName'] = tracking.get('appName')
                ev['appId'] = tracking.get('appId')
                u_df = test_pl.filter(pl.col('email').str.contains(tracking.get('owner').get('email')))
                up_df = test_pl.filter(pl.col('email').str.contains(tracking.get('updatedBy').get('email')))
                if len(u_df['_idnew']) == 0:
                    u_df = test_pl.filter(pl.col('id').str.contains(tracking.get('owner').get('id')))
                    if len(u_df['_idnew']) > 0:
                        print(f"Num:{i}")
                        ev['submitted_by'] = u_df['_idnew'][0]
                        ev['created_by']=u_df['_idnew'][0]
                else:
                    ev['submitted_by'] = u_df['_idnew'][0]
                    ev['created_by']=u_df['_idnew'][0]
                ev['updated_by'] = up_df['_idnew'][0]
                ev['created_at'] = tracking.get('createdAt') or tracking.get('created')
                ev['updated_at'] = tracking.get('updatedAt') or tracking.get('updated')
                ev['submitted_at'] = tracking.get('createdAt') or tracking.get('created')
                del ev['tracking'] 
            if not ev.get('approval1'): #64c2c2d2c511034f71d4d6d5
                ev['completed'] = True
                ev['deferred'] = False
            if ev.get('approval1'):
                ev['completed'] = True
                ev['approval1']['approved_at'] = tracking.get('createdAt') or tracking.get('created')
                approval1 = ev.get('approval1')
                if approval1.get('status') == 'DEFERRED':
                    ev['deferred'] = True
                else:
                    if not ev.get('deferred'):
                        ev['deferred'] = False
            if ev.get('approval2'):
                ev['approval2']['approved_at'] = tracking.get('createdAt') or tracking.get('created')
                approval2 = ev.get('approval2')
                if approval2.get('status') == 'DEFERRED':
                    ev['deferred'] = True

            if ev.get('approval3'):
                ev['approval3']['approved_at'] = tracking.get('createdAt') or tracking.get('created')
                approval3 = ev.get('approval3')
                if approval3.get('status') == 'DEFERRED':
                    ev['deferred'] = True
            if ev.get('approval4'):
                ev['approval4']['approved_at'] = tracking.get('createdAt') or tracking.get('created')
                approval4 = ev.get('approval4')
                if approval4.get('status') == 'DEFERRED':
                    ev['deferred'] = True

            if i == 2:
                break
            i=i+1
            writer.write(ev)