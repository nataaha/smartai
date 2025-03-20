import os
import numpy as np
from transformers import AutoModel, AutoTokenizer,  AutoModelForCausalLM, LlamaTokenizer, LlamaForCausalLM,MixtralForCausalLM
from safetensors.torch import load_file
import torch
#import flash_attn

class TritonPythonModel:
    def initialize(self, args):
        # Load the model and tokenizer
        """
        Initialize the Triton Python model.

        This function is called once when the model is loaded. It is responsible for loading the model and tokenizer
        and preparing them for inference.

        Args:
            args (dict): A dictionary containing the model's configuration and hyperparameters.

        Returns:
            None
        """
        model_dir = os.path.join(args["model_repository"])
        self.tokenizer = AutoTokenizer.from_pretrained('NousResearch/Hermes-3-Llama-3.1-8B', trust_remote_code=True)
        
        # Load the .safetensors weights
       # model_weights = load_file(os.path.join(model_dir))
        self.model = AutoModelForCausalLM.from_pretrained("NousResearch/Hermes-3-Llama-3.1-8B")
        """self.model = LLamaForCausalLM.from_pretrained(
            "NousResearch/Hermes-3-Llama-3.1-8B",
            torch_dtype=torch.float16,
            device_map="auto",
            load_in_8bit=False,
            load_in_4bit=True,
            use_flash_attention_2=True
        )"""

    def execute(self, requests):
        print(requests)
        responses = []
        for request in requests:
            
            input_ids = self.tokenizer(request, return_tensors="pt").input_ids.to("cpu")
            generated_ids = self.model.generate(input_ids, max_new_tokens=750, temperature=0.8, repetition_penalty=1.1, do_sample=True, eos_token_id=self.tokenizer.eos_token_id)
            response = self.tokenizer.decode(generated_ids[0][input_ids.shape[-1]:], skip_special_tokens=True, clean_up_tokenization_space=True)
            # Decode the input text
            #input_text = request.inputs[0].as_numpy()[0].decode("utf-8")
            
            # Tokenize the input
            #inputs = self.tokenizer(input_text, return_tensors="pt")
            
            # Perform inference
            #with torch.no_grad():
            #    outputs = self.model(**inputs)
            
            # Process the output (example: extract embeddings)
            #output_embedding = outputs.last_hidden_state.mean(dim=1).squeeze().numpy()
            
            # Encode the output as a string (or any desired format)
            #responses.append(output_embedding.tobytes())
            print(response)
            print(f"type: {type(response)}")
            #responses.append(response)
        return responses