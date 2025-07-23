import jsonlines as jl
import polars as pl

test_pl = pl.read_csv('/home/mickie/user_backup.csv')

with jl.open('/home/mickie/events.json') as reader:
    with jl.open('/home/mickie/test_uac_event_out.json', mode='w') as writer:
        with jl.open('/home/mickie/backup_fs_files.json') as f:

            i = 0
            for ev in reader:
                for k,v in ev.items():
                    if isinstance(v,str) and v.startswith('https://'):
                        parts = v.rsplit('/',1)
                        filename = ''
                        for upl in f:
                            if upl.get('metadata'):
                                if upl.get('metadata').get('fileId') == parts[-1]:
                                    filename = upl.get('metadata').get('originalname') or upl.get(filename) or ''
                                    break
                        ev[k] = {
                            'id':parts[-1],
                            'filename': filename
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

                if ev.get('ehlo'):
                    del ev['ehlo'] 
                if ev.get('envelope'):
                    del ev['envelope'] 
                if ev.get('tracking'):
                    tracking = ev.get('tracking')
                    ev['appName'] = tracking.get('appName')
                    ev['appId'] = tracking.get('appId')
                    u_df = test_pl.filter(pl.col('id').str.contains(tracking.get('owner').get('id')))
                    up_df = test_pl.filter(pl.col('id').str.contains(tracking.get('updatedBy').get('id')))
                    ev['submitted_by'] = u_df['_idnew'][0]
                    ev['updated_by'] = up_df['_idnew'][0]
                    ev['created_at'] = tracking.get('createdAt') or tracking.get('created')
                    ev['updated_at'] = tracking.get('updatedAt') or tracking.get('updated')
                    ev['submitted_at'] = tracking.get('createdAt') or tracking.get('created')
                    del ev['tracking']
                if ev.get('approval1'):
                    ev['completed'] = True
                    ev['approval1']['approved_at'] = tracking.get('createdAt') or tracking.get('created')
                    approval1 = ev.get('approval1')
                    if approval1.get('status') == 'DEFERRED':
                        ev['deferred'] = True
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

                if i == 3:
                    break
                i=i+1
                writer.write(ev)