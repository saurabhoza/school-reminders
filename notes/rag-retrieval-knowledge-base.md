# RAG retrieval knowledge base

In School Reminders, retrieval finds the school-mail evidence needed to answer a parent's question. Generation can combine that evidence into an answer. The local preview returns a verbatim cited passage from the configured samples or private school archive. It embeds free-form questions with MiniLM on the local machine and searches in Supabase. [Chat backend](../src/school_reminders/rag/chat_local.py)

For each question, make two decisions. **The retrieval method** determines how to find evidence. **The retrieval level** determines how much evidence to consider together. For example, hybrid search can find one passage about a trip, then the application can read the neighboring paragraph for a deadline.

## Retrieval methods

| Method | School example | When to use it and why |
| --- | --- | --- |
| Keyword search | “Where did the school mention World Book Day?” | Use Postgres `tsvector` when the parent knows the event name, class name, or phrase. Search can use those specific terms to distinguish otherwise similar notices. [PostgreSQL text search](https://www.postgresql.org/docs/current/textsearch-controls.html) |
| Semantic search | “Do I need to send food for the museum trip?” | Use local MiniLM and `pgvector` when the parent may phrase the question differently from the source. A vector comparison can bring back “Please bring a packed lunch.” Encode both the query and passages with the same model revision. [pgvector querying](https://github.com/pgvector/pgvector#querying) |
| Hybrid search | “Should I send food for Oak class’s museum trip?” | Run keyword and semantic search when both the named event or class and the meaning of the question matter. Combine the ranked lists with reciprocal rank fusion. A passage can gain rank from either list and gains more when both rank it highly. Apply explicit audience constraints before scoring. [Supabase hybrid search](https://supabase.com/docs/guides/ai/hybrid-search) |
| Structured SQL lookup | “What’s happening for Year 4 next week?” | Query verified reminder records when the question needs dates, audiences, status, sorting, or a complete list. Filter event dates using `Europe/London` calendar boundaries and include applicable whole-school events. Surface incomplete coverage if extraction is still pending. [Reminder query](../src/school_reminders/persistence.py) |
| Direct lookup by citation ID | The parent clicks **Year 4 museum trip** beneath an answer. | Use the citation ID when the exact excerpt is already known. Recheck access to the cited source when opening it. This gives the parent the same source words the answer relied on. [Citation lookup](../src/school_reminders/rag/chat_local.py) |

Metadata filters work alongside the search methods. Scope results to the authorized household and eligible audience before ranking. If a parent asks specifically about Oak class, a similar Maple class notice is unsuitable even if it scores highly. The synthetic preview checks the named class against the passage text. A production parent-facing system also needs trusted identity and audience rules.

## Retrieval and aggregation levels

The examples below use synthetic school scenarios. The local preview implements passage retrieval and citation lookup. Broader grouping and calendar aggregation describe how the design can be extended.

| Level | Example | When to use it and why |
| --- | --- | --- |
| Passage or chunk | “Do I need to send lunch for the museum trip?” Retrieve the line “Please bring a packed lunch.” | Use for one instruction, time, or location. A focused chunk makes the result easy to cite and keeps unrelated text out of the answer. Store the original snapshot ID and character offsets. |
| Section or group of neighboring passages | A newsletter has an **Oak class museum trip** heading, a date in the first paragraph, and a packing list in the next. The parent asks “What should Oak class bring, and when?” | Search small chunks, then fetch the authorized heading or relevant neighbors from the same section. This keeps the date, class, and packing instructions together when a split separates them. [Structure-aware chunking](https://learn.microsoft.com/en-us/azure/architecture/ai-ml/guide/rag/rag-chunking-phase) |
| Single email or newsletter | “What did the museum-trip notice say about meeting, lunch, and collection?” Those instructions are spread across that notice. | Use the document as the boundary when the parent refers to one notice. Gather the relevant authorized passages within it and cite each instruction. For a long newsletter, use the document ID to scope the search and select the passages that address the question. |
| Conversation or Gmail thread | The first message gives a meeting time of 09:00. A reply explicitly moves it to 09:30. The parent asks “Did the meeting time change?” | Retrieve the relevant messages in the thread to follow a correction. Preserve both time quotes and their receipt order. Treat the later time as current when the reply explicitly updates the earlier one. |
| Event across several sources | A trip announcement gives the date, a separate form reminder gives the payment deadline, and a newsletter lists what to pack. The parent asks “What do I need to do for the trip?” | Group evidence by the same event and audience when the information is scattered across emails or newsletters. Combine the verified facts, cite each source, and surface conflicts if the evidence leaves a detail uncertain. |
| Date range or record set | “Which Year 4 events are next week?” Return the matching active reminders in date order. | Use SQL over verified reminder records when the parent expects every eligible item. A top-results search can help find background on a selected event after the list has been built. |
| Numerical aggregate | “How many Year 4 deadlines are due this month?” Count the verified active deadlines in the date range and offer the underlying citations. | Use SQL `COUNT` over the eligible records, with deduplication by the appropriate deadline identity. This makes the count reproducible and keeps repeated announcements from inflating it. Explain missing coverage if any dates are unresolved. [PostgreSQL aggregate functions](https://www.postgresql.org/docs/current/functions-aggregate.html) |

## What the Supabase comparison showed

We tested five questions against three approved synthetic emails and compared the first result. Vector search scored **5/5**. The initial hybrid search scored **4/5** because a Maple class notice repeated “send food” and outranked the Oak class notice for an Oak class question. Requiring the named class in both candidate lists brought hybrid search to **5/5** on the same questions.

The final hybrid search **tied vector search on this small test**. The keyword branch also found an approved passage whose stored embedding was missing. The tests checked that citations reopened the exact excerpts and rolled back the temporary emails. [Comparison test](../tests/integration/test_hybrid_search_live.py) · [Run it locally](../README.md#test-chat-against-the-supabase-sample)

When testing a larger archive, compare the top result and the first few results on labeled questions. Include paraphrases, exact class names, corrections, and questions with no matching evidence. Check source access, audience, and citation correctness separately from ranking quality.

## Where Groq fits

The existing optional notice extractor uses Groq to propose structured reminders, then Python verifies source quotes. The local chat preview uses MiniLM and Supabase to retrieve and display source text when a match passes the relevance check. [Email extraction entry point](../src/school_reminders/cli.py) · [Hybrid search implementation](../src/school_reminders/rag/repository.py)

A generation model becomes useful when a parent needs several retrieved sources combined into a checklist. For example, “The trip moved to 24 May, return the permission slip by 19 May, and bring a packed lunch” can carry a separate citation for each claim. Groq is one possible provider for that generation step. Sending school evidence or family questions to an external AI service requires an explicit product decision. [Groq text generation](https://console.groq.com/docs/text-chat)
