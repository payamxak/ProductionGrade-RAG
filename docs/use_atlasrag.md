# Use AtlasRAG

Start the API and worker with the [run guide](run_atlasrag.md). The examples use PowerShell and the default local API at `http://127.0.0.1:8000/api/v1`. You can also open [Swagger UI](http://127.0.0.1:8000/docs), run register and login there, then use **Authorize** with the returned access token and execute the same routes. Swagger UI is disabled in production.

For a graphical experience, open the [Atlas chat workspace](http://127.0.0.1:8000/). Upload files, ask a question, or choose **Try sample chat** without signing in. Guest sessions create isolated accounts in the local database; the generated password is not retained, so sign in or register normally before uploading documents you want to access across sessions. Open Sources to see ingestion status, inspect documents and restrict retrieval to selected files. Click an answer's numbered citation to read the quoted text and its provenance. Your account's conversations are saved automatically.

Use the appearance button in the top bar to switch between light and dark glass themes. In the composer, select Hybrid, Keyword, or Vector retrieval and open the settings button to adjust the evidence limit, reranking, file type, page, and section filters. These settings apply to subsequent questions until you reset them. The source library also supports filename search, manual refresh, and selecting indexed documents. Open a document to see its metadata and, as a workspace owner or admin, browse its indexed text.

## 1. Register, sign in, and create a workspace

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
$suffix = [guid]::NewGuid().ToString('N').Substring(0, 12)
$email = "reader-$suffix@example.com"
$password = [guid]::NewGuid().ToString('N')

Invoke-RestMethod -Method Post -Uri "$api/auth/register" -ContentType 'application/json' -Body (@{
    email = $email
    password = $password
    display_name = 'Local Reader'
} | ConvertTo-Json) | Out-Null

$tokens = Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType 'application/json' -Body (@{
    email = $email
    password = $password
} | ConvertTo-Json)
$headers = @{ Authorization = "Bearer $($tokens.access_token)" }

$workspace = Invoke-RestMethod -Method Post -Uri "$api/workspaces" -Headers $headers -ContentType 'application/json' -Body (@{
    name = 'Local Documents'
    slug = "local-docs-$suffix"
} | ConvertTo-Json)
$workspaceUrl = "$api/workspaces/$($workspace.id)"
```

The account that creates the workspace becomes its owner. The access token lasts 15 minutes by default. To continue after it expires, send `{"refresh_token":"..."}` to `POST /auth/refresh` and replace both tokens and the header with the returned values, or sign in again. `POST /auth/logout` with a valid access token revokes the pair.

## 2. Upload a document and wait for indexing

Run from the repository root with `curl.exe` available. An accepted upload returns HTTP 202 and contains `document_id`, `job_id`, and the document's initial `queued` status.

```powershell
$upload = curl.exe --fail --silent --show-error `
    -H "Authorization: Bearer $($tokens.access_token)" `
    -F 'file=@evals/sample_documents/permits.md;type=text/markdown' `
    "$workspaceUrl/documents" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $upload.job_id) { throw 'Upload failed' }

$jobUrl = "$workspaceUrl/jobs/$($upload.job_id)"
$deadline = (Get-Date).AddSeconds(60)
do {
    $job = Invoke-RestMethod -Uri $jobUrl -Headers $headers
    if ($job.status -in @('succeeded', 'failed', 'cancelled')) { break }
    Start-Sleep -Seconds 1
} while ((Get-Date) -lt $deadline)
if ($job.status -ne 'succeeded') {
    throw "Ingestion did not succeed: $($job.status) $($job.last_error_code)"
}
```

Upload your own file by changing the path and MIME together:

| Extension | Multipart MIME type |
| --- | --- |
| `.pdf` | `application/pdf` |
| `.docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` |
| `.txt` | `text/plain` |
| `.md`, `.markdown` | `text/markdown` |

Use UTF-8 for text and Markdown. PDFs need extractable text; scanned and encrypted PDFs require preparation before upload. Documents need to be indexed to appear in retrieval. To inspect the result, call `GET /workspaces/{w}/documents/{d}` or append `/chunks` to see indexed text and its provenance.

## 3. Search and ask

```powershell
$body = @{
    question = 'When are blue permits issued?'
    document_ids = @($upload.document_id)
    retrieval_config = @{ mode = 'hybrid'; limit = 5; rerank = $false }
} | ConvertTo-Json -Depth 4

$search = Invoke-RestMethod -Method Post -Uri "$workspaceUrl/search" -Headers $headers -ContentType 'application/json' -Body $body
$search.results | Select-Object document_name, section_title, lexical_rank, vector_rank, fusion_score

$reply = Invoke-RestMethod -Method Post -Uri "$workspaceUrl/query" -Headers $headers -ContentType 'application/json' -Body $body
$reply.answer
$reply.citations | Select-Object document_name, section_title, page_number, quote
```

`/search` returns ranked chunks. Use `lexical` for keyword retrieval, `vector` for embedding distance, or `hybrid` to combine their ranks. Set `document_ids` to an empty array or omit it to search across all authorized documents in the workspace. Optional `page_number`, `section_title`, and `extension` filters narrow results. Page numbering starts at 1 for PDFs.

`/query` retrieves a bounded set of chunks, returns excerpts with numbered source markers, and creates a private conversation if none was supplied. With the fixture, expect an excerpt containing “Blue permits are issued in May.” Follow a marker such as `[1]` to the matching `citation_index`; the citation identifies the document, chunk, page or section when available, and the quoted text. If `insufficient_evidence` is true, try a more specific question, check your filters, or add a relevant document.

## 4. Keep history, leave feedback, or manage documents

Route paths below are relative to `$api`. Use the bearer header on each request.

| Task | Request |
| --- | --- |
| Continue the exchange | `POST /workspaces/{w}/query` with a new question and `conversation_id` from the previous reply, or `POST /workspaces/{w}/conversations/{c}/messages` with the new question and retrieval options. Each question is searched on its own, so name the subject in follow-ups. |
| View or delete private history | `GET /workspaces/{w}/conversations` to list, `GET /workspaces/{w}/conversations/{c}` to read the exchange, or `DELETE /workspaces/{w}/conversations/{c}` to remove it. |
| Rate an answer | `POST /messages/{m}/feedback` with the reply's `message_id` and a body such as `{"rating":"positive","comment":"The date is clear."}`. |
| Share a workspace | Ask the other person to register. As owner, use `POST /workspaces/{w}/members` with their `user_id` and role `viewer`, `member`, or `admin`. Viewers can read and query; members can also upload; admins can manage ordinary memberships and documents. Each user's conversations remain private. |
| Retry, cancel, or reindex | `POST /workspaces/{w}/jobs/{j}/retry` for an eligible failed job, `POST /workspaces/{w}/jobs/{j}/cancel` for a pending job, or `POST /workspaces/{w}/documents/{d}/reprocess` to queue the stored original again. Poll the job after a retry or reprocess. |
| Remove a source | `DELETE /workspaces/{w}/documents/{d}` removes it from future retrieval. Private conversations can retain historical citation snapshots. |

For route details and the error format, see the [API reference](api.md). Use the response's `X-Request-ID` to find the matching log entry. See the [module reference](modules.md) for the ranking, answer, and citation logic behind this workflow.
