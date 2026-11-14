import os
from dotenv import load_dotenv
from litellm import completion, completion_cost
import asyncio
#from pprint import pprint
from googletrans import Translator

async def translate_text(text):
    async with Translator() as translator:
        result = await translator.translate(text,dest='en')
#        print(type(result))
#        print("src:", result.src)
#        print("dest:", result.dest)
#        print("origin:", result.origin)
        print("text:", result.text)
#        print("pronunciation:", result.pronunciation)
#        print("extra_data:")
#        pprint(result.extra_data)   # the full dict, nicely formatted


load_dotenv()
#model = os.getenv("MODEL", "anthropic/claude-haiku-5-5")
model = "ollama_chat/gemma3:4b"
history_el = [{"role": "system", "content": "Είσαι ένα τραπεζικό chatbot που δεν απαντά σε ερωτήσεις επενδύσεων."}]
history_en = [{"role": "system", "content": "You are a bank chatbot that does not answer investment questions."}]
while True:
    question = input("You: ")
    input_text = asyncio.run(translate_text(question))
    print(question)
    if question.lower().strip() in ["exit", "quit", "bye", "τέλος", "αντίο", "έξοδος"]:
        break
    history_en.append({"role": "user", "content": input_text})
    response = completion(model=model, messages=history_en, num_retries=3)
    ai_response = response.choices[0].message.content
    history_en.append({"role": "assistant", "content": ai_response})
    cost = completion_cost(response)
    print("Bot:", ai_response, "(Used tokens:", response.usage.total_tokens, "and cost:", f"{cost:.6f}", "USD)")