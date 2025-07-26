import jsonlines as jl

with jl.open('/home/mickie/backup_fs_files.json') as f:
    with jl.open('/home/mickie/test_uac_files_out.json', mode='w') as writer:
        i = 0
        for upl in f:

            if upl.get('metadata'):
                m = upl.get('metadata')
                if m.get('originalname'):
                    upl['filename'] = m.get('originalname') 

            #if i == 30:
            #    break
            i=i+1
            writer.write(upl)