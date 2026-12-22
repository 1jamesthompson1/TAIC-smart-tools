# Smart Assistant

The assistant answers questions about TAIC, ATSB, and TSB reports. It can
search the database, read a report, analyse result sets, and explain what it
found.

You should treat it like an assistant at work rather than a search engine. When you ask it a question give it some context to understand what you are talking about.

## Asking a question

1. Type your question in the composer.
2. Press **Enter** or click **Send**.
3. Read the answer and ask a follow-up if needed.

Press **Shift + Enter** for a new line instead of sending.

Each conversation has its own context. The assistant cannot reference an
earlier conversation unless you include that information in the current one.

## Steering a response (a polite interruption)

While the assistant is working, you can send another message which will be given to the model when it finishes its current thought.

1. Type the correction in the composer.
2. Click **Steer** (or press **Enter**).

This is useful when you want to add additional context or ask it something else (which it will respond to after finishing the current answer).


## Editing and retrying

If the assistant's answer is quite wrong and it just didn't understand it it might be best ot edit your question. You can press the little edit symbol next to your question to change it. This can be quicker and more effective than sending a follow-up question.

## Activity and tools

The assistant chooses tools automatically. Reasoning and tool calls are grouped
into one collapsible activity block per turn. Expand it to see the planning
steps, tool arguments, and tool output.

## Managing conversations

The sidebar shows your saved conversations.

- **New** starts a fresh conversation.
- The sidebar search filters old conversations by title or ID.
- **Delete** removes a conversation.
- **PDF** downloads the current conversation as a transcript.

Conversations save automatically.

### Example question

```
I would like previous recommendations made by TAIC regarding this Safety issue:
 Operator’s response to adverse weather conditions is not fit for purpose and is not consistent throughout New Zealand, increasing the risk of an accident occurring.

For each recommendation give me a summary of the report occurrence, the safety issue if present, and the recommendation made. Include url as well.
```

## Tips

- Include report IDs or agency IDs when you know them.
- Say which agency, mode, or year range you mean.
- Ask for a table or a short summary when the answer is long.
- For a broad search, let the assistant analyse the results rather than
  pasting hundreds of rows into the chat.
