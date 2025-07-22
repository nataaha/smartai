import jsonlines as jl
with jl.open('/home/mickie/events.json') as reader:
    with jl.open('/home/mickie/test_uac_event_out.json', mode='w') as writer:
        i = 0
        for ev in reader:
            if i == 3:
                break
            i=i+1
            writer.write(ev)