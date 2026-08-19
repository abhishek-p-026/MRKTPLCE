# Build stage — go-sqlite3 requires CGO + gcc, so build with the full Debian golang image.
FROM golang:1.25 AS build

WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download

COPY . .
RUN CGO_ENABLED=1 go build -o /usr/local/bin/whatsapp-bridge .

# Runtime — same image family so the CGO-linked binary has libc available.
FROM golang:1.25

COPY --from=build /usr/local/bin/whatsapp-bridge /usr/local/bin/whatsapp-bridge

# The host mounts ./mcp-servers/whatsapp-mcp/whatsapp-bridge here so the
# SQLite store (store/) is shared with the Python MCP server containers.
WORKDIR /bridge

EXPOSE 8080
CMD ["/usr/local/bin/whatsapp-bridge"]