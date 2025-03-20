from tensorrt_llm import LLM, SamplingParams
import os

class TritonPythonModel:
    def initialize(self, args):
        # Load the model and tokenizer
        model_dir = os.path.join(args["model_repository"], "safetensors_model")
        self.llm = LLM(model="TinyLlama/TinyLlama-1.1B-Chat-v1.0")
        self.sampling_params = SamplingParams(temperature=0.8, top_p=0.95)

        

    def execute(self, requests):
        print(f"Request:",requests)
        responses = []
        for request in requests:
            # Decode the input text
            input_text = request.inputs[0].as_numpy()[0].decode("utf-8")
            
            # Tokenize the input
            inputs = self.tokenizer(input_text, return_tensors="pt")
            
            # Perform inference
            outputs = self.llm.generate(inputs, self.sampling_params)

            # Print the outputs.
            for output in outputs:
                prompt = output.prompt
                generated_text = output.outputs[0].text
                print(f"Prompt: {prompt!r}, Generated text: {generated_text!r}")
                # Encode the output as a string (or any desired format)
                responses.append({
                    "prompt": f"{prompt!r}",
                    "generated_text": f"{generated_text!r}", 
                })
        return responses
