import os
from dotenv import load_dotenv
from litellm import completion, completion_cost

load_dotenv()
#model = os.getenv("MODEL", "anthropic/claude-haiku-5-5")
model = "ollama_chat/gemma3:4b"
history = [{"role": "system", "content": "You are a bank chatbot that does not answer investment questions."}]
while True:
    question = input("You: ")
    if question.lower().strip() in ["exit", "quit", "bye", "τέλος", "αντίο", "έξοδος"]:
        break
    history.append({"role": "user", "content": question})
    response = completion(model=model, messages=history, num_retries=3)
    ai_response = response.choices[0].message.content
    history.append({"role": "assistant", "content": ai_response})
    cost = completion_cost(response)
    print("Bot:", ai_response, "(Used tokens:", response.usage.total_tokens, "and cost:", f"{cost:.6f}", "USD)")