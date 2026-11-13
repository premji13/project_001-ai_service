# project_001-ai_service

Document chatbot API. The service exposes:

- `POST /chatbot/upload` - upload a `.txt`, `.pdf`, `.doc`, or `.docx` document as multipart form field `file`.
- `GET /chatbot/documents` - list uploaded documents.
- `POST /chatbot/ask/{document_id}` - ask a question with a JSON body such as `{"question": "..."}`.
- `DELETE /chatbot/documents/{document_id}` - delete a document and its stored vectors.

Interactive API documentation is available at `/docs`.

All `/chatbot/*` routes require an `Authorization: Bearer <token>` header. The health endpoint (`GET /`) is public. Tokens must use HS256, include an `exp` expiry, and contain the user's email address in the `sub` claim. The identity service provisions users and issues tokens; this service does not provide registration or login endpoints.

Set `SECRET_KEY` in the deployment environment to the same secret used by the identity service. It must be at least 32 bytes long. Do not commit the secret to source control. The token issuer controls token lifetime; this service validates the `exp` claim.

Document operations are scoped to the authenticated email address. New documents store that email as their owner. Existing documents owned by numeric user IDs are not automatically associated with email addresses and remain inaccessible until assigned to an email.

## Deploying with Docker

Build the image from the repository root and deploy it as a Northflank service using the included `Dockerfile`. The container listens on `0.0.0.0` and uses the `PORT` environment variable when provided (otherwise port `8000`); configure the Northflank service port to match.

Set these variables in the Northflank service configuration:

- `DATABASE_URL` — reachable PostgreSQL database URL, using the `postgresql+psycopg://` driver.
- `SECRET_KEY` — the HS256 signing secret shared with the identity service (at least 32 bytes).
- `OPENAI_API_KEY`, `PINECONE_API_KEY`, and `GROQ_API_KEY` — credentials for embeddings, vector storage, and chat completions.
- `PINECONE_INDEX_NAME` and `PINECONE_ENVIRONMENT` are optional; the service has defaults.

Do not copy or bake `.env` files into the image; provide secrets as Northflank environment variables.
