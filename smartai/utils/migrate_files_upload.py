import jsonlines as jl

with jl.open('/home/mickie/test_uac_files_out.json') as f:
    with jl.open('/home/mickie/test_uac_upload_all.json', mode='w') as writer:
        i = 0
        for upl in f:

            if upl.get('metadata'):
                if upl.get('_id'):
                    upl['upload_id'] = upl.get('_id')
                    del upl['_id']
                m = upl.get('metadata')
                if m.get('originalname'):
                    upl['filename'] = m.get('originalname')
                if m.get('fileId'):
                    upl['file_id'] = m.get('fileId')
                
                upl['appName'] = 'accreditation'
                upl['appId'] = 'accreditation'
                upl['description'] = None
                if upl.get('contentType'):
                    upl['content_type'] = upl.get('contentType')
                    del upl['contentType']

                if upl.get('uploadDate'):
                    upl['upload_time'] = upl.get('uploadDate')
                    upl['updated_at'] = upl.get('uploadDate')
                    upl['created_at'] = upl.get('uploadDate')
                    del upl['uploadDate']

                del upl['metadata']
                if upl.get('length'):
                    del upl['length']
                if upl.get('chunkSize'):
                    del upl['chunkSize']
                writer.write(upl)
            #if i == 30:
            #    break
            i=i+1
           