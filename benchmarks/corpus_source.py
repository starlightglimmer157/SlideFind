"""The text of the evaluation corpus, written for SlideFind's benchmark.

Every page and slide below was written by hand for this project and is
released with the repository (see LICENCE). The relevance judgments in
``benchmarks/qrels.csv`` were written from this text, according to the
guidelines in ``benchmarks/README.md``, without consulting search output.

``python -m benchmarks make-corpus`` turns this module into the files under
``benchmarks/corpus/files/`` and rewrites ``benchmarks/corpus/manifest.json``.
"""

from dataclasses import dataclass

from .docgen import SlideSpec

LICENCE = "CC0-1.0 (written for the SlideFind benchmark; no third-party text)"

# A deliberately unreadable file: indexing must report it and carry on.
CORRUPT_FILE = "misc/broken-slides.pptx"
CORRUPT_BYTES = b"PK\x03\x04 this is not a complete PowerPoint package\n"


@dataclass(frozen=True)
class PdfDoc:
    path: str
    title: str
    pages: tuple[str, ...]


@dataclass(frozen=True)
class PptxDoc:
    path: str
    title: str
    slides: tuple[SlideSpec, ...]


Document = PdfDoc | PptxDoc

DOCUMENTS: tuple[Document, ...] = (
    PdfDoc(
        "algorithms/heaps-and-priority-queues.pdf",
        "Heaps and Priority Queues",
        (
            "A binary heap is a complete binary tree stored in an array. In a min-heap every "
            "parent key is smaller than or equal to its children, so the smallest key sits at "
            "the root. Insert appends the new key and sifts it up; extract-min moves the last "
            "key to the root and sifts it down. Both operations take O(log n) time.",
            "A priority queue is an abstract data type that always returns the element with "
            "the highest priority. Heaps are the usual way to implement a priority queue: "
            "insert and extract-min run in O(log n), and peek runs in O(1). Schedulers, event "
            "simulations and Dijkstra's algorithm all rely on a priority queue.",
            "Heapsort builds a max-heap from the input and then repeatedly swaps the root with "
            "the last element and sifts it down. It sorts in place in O(n log n) time but is "
            "not stable. Building the heap bottom-up takes only O(n) time.",
            "Exercises. 1. Show the array after inserting 5, 3, 8 and 1 into an empty min-heap. "
            "2. Explain why a sorted array is a valid min-heap. 3. Compare a binary heap with a "
            "balanced search tree for a queue of tasks.",
        ),
    ),
    PptxDoc(
        "algorithms/graph-algorithms.pptx",
        "Graph Algorithms",
        (
            SlideSpec(
                "Graph Algorithms",
                "Representations, traversal and shortest paths",
                "Introduce the course unit on graphs.",
            ),
            SlideSpec(
                "Breadth-First Search",
                "BFS explores a graph level by level using a FIFO queue. On an unweighted graph "
                "it finds shortest paths in O(V + E) time.",
                "Draw the frontier expanding one level at a time.",
            ),
            SlideSpec(
                "Depth-First Search",
                "DFS follows one branch as deep as possible before backtracking, using recursion "
                "or an explicit stack. It is the basis of topological sorting and cycle detection.",
            ),
            SlideSpec(
                "Dijkstra's Algorithm",
                "Dijkstra computes single-source shortest paths on a graph with non-negative edge "
                "weights. It repeatedly removes the closest unvisited vertex from a priority "
                "queue and relaxes its edges.",
                "With a binary heap the running time is O((V + E) log V).",
            ),
            SlideSpec(
                "Graph Representations",
                "An adjacency list stores the neighbours of each vertex and suits sparse graphs. "
                "An adjacency matrix uses V by V memory but answers edge queries in constant time.",
                "Ask which representation Dijkstra needs.",
            ),
        ),
    ),
    PptxDoc(
        "algorithms/sorting-algorithms.pptx",
        "Sorting Algorithms",
        (
            SlideSpec(
                "Merge Sort",
                "Merge sort splits the array in half, sorts both halves and merges them. It runs "
                "in O(n log n) time and is stable.",
            ),
            SlideSpec(
                "Quicksort",
                "Quicksort partitions the array around a pivot and sorts the parts recursively. "
                "Its average time is O(n log n), but a bad pivot gives quadratic time.",
            ),
            SlideSpec(
                "Heapsort",
                "Heapsort uses a binary heap to sort in place in O(n log n) time.",
                "Compare with the heapsort page of the heaps handout.",
            ),
        ),
    ),
    PdfDoc(
        "web/http-fundamentals.pdf",
        "HTTP Fundamentals",
        (
            "HTTP is the request and response protocol of the web. A client sends a request line "
            "with a method such as GET or POST, a path and headers; the server answers with a "
            "status code, headers and an optional body. HTTP/1.1 keeps connections open so "
            "several requests can reuse them.",
            "Status codes are grouped by their first digit. Codes from 200 to 299 mean success, "
            "for example 200 OK and 201 Created. Codes from 300 mean redirection, codes from 400 "
            "mean a client error such as 404 Not Found, and codes from 500 mean a server error "
            "such as 503 Service Unavailable.",
            "HTTP itself runs on top of TCP/IP. TCP provides a reliable, ordered byte stream "
            "between two hosts, and IP routes the packets. HTTPS adds TLS encryption between "
            "HTTP and TCP.",
        ),
    ),
    PptxDoc(
        "web/rest-api-design.pptx",
        "REST API Design",
        (
            SlideSpec(
                "Designing a REST API",
                "Resources, methods, status codes and versioning",
                "This deck is about HTTP APIs, not about library APIs.",
            ),
            SlideSpec(
                "Resources and Methods",
                "Name resources with nouns such as /orders and /orders/42. Use GET to read, POST "
                "to create, PUT to replace and DELETE to remove a resource.",
                "Remind the class that GET must not change server state.",
            ),
            SlideSpec(
                "Status Codes in an API",
                "Return 201 Created with a Location header after a POST, 404 Not Found for a "
                "missing resource and 409 Conflict when the request clashes with the current "
                "state.",
                "HTTP status codes are the API's error vocabulary.",
            ),
            SlideSpec(
                "Versioning and Pagination",
                "Version the API in the path, for example /v2/orders, and page long collections "
                "with limit and offset parameters.",
                "Pagination keeps responses small.",
            ),
        ),
    ),
    PdfDoc(
        "programming/cpp-templates-and-stl.pdf",
        "C++ Templates and the STL",
        (
            "C++ templates let one function or class work with many types. The compiler "
            "generates a separate instance of the template for each type it is used with, so "
            "generic C++ code runs as fast as hand-written code.",
            "The Standard Template Library provides containers such as vector, map and "
            "priority_queue. The priority_queue adaptor keeps the largest element on top using "
            "a binary heap stored in a vector. In other words, it is a ready-made priority "
            "queue.",
            "C# and Java use generics instead of templates. Generics are checked once and share "
            "one compiled body, while C++ templates are expanded for every type. C++ also "
            "supports templates with non-type parameters such as array sizes.",
        ),
    ),
    PptxDoc(
        "programming/memory-management.pptx",
        "Memory Management in C++",
        (
            SlideSpec(
                "Stack and Heap Memory",
                "Local variables live on the stack and are freed automatically. Objects created "
                "with new live on the heap until they are deleted.",
                "Heap memory here is the free store, not the heap data structure.",
            ),
            SlideSpec(
                "Smart Pointers",
                "unique_ptr owns an object alone and shared_ptr counts references. Both release "
                "heap memory when the last owner goes away.",
            ),
            SlideSpec(
                "Memory Leaks",
                "A leak happens when heap memory is never released. Tools such as Valgrind and "
                "AddressSanitizer report leaks in C++ programs.",
                "Demo a leak and its fix.",
            ),
        ),
    ),
    PdfDoc(
        "databases/indexing-and-b-trees.pdf",
        "Database Indexes",
        (
            "A database index speeds up lookups by keeping keys in a sorted structure. Without "
            "an index, a query must scan every row of the table.",
            "Most relational databases store indexes as B-trees. A B-tree keeps keys sorted in "
            "wide nodes so that a search, insert or delete touches only O(log n) pages on disk.",
            "An inverted index maps each term to the documents and positions where it occurs. "
            "Search engines use inverted indexes to answer keyword and phrase queries quickly.",
        ),
    ),
    PptxDoc(
        "databases/sql-queries.pptx",
        "Writing SQL Queries",
        (
            SlideSpec(
                "SELECT Basics",
                "SELECT chooses columns, FROM names the table and WHERE filters rows. ORDER BY "
                "sorts the result.",
            ),
            SlideSpec(
                "Joins",
                "An inner join returns the rows that match in both tables; a left join keeps "
                "every row of the left table.",
                "Draw two overlapping circles.",
            ),
            SlideSpec(
                "Query Plans",
                "EXPLAIN shows whether a query uses an index or scans the whole table. Add an "
                "index on the columns used in WHERE and JOIN conditions.",
            ),
        ),
    ),
    PdfDoc(
        "misc/team-meeting-notes.pdf",
        "Project Meeting Notes",
        (
            "Weekly meeting. Attendees discussed the release schedule, the search page design "
            "and the queue of open support tickets. Next meeting on Thursday.",
            "Action items: update the user guide, fix the broken link on the download page, and "
            "order new chairs for the meeting room.",
        ),
    ),
    PptxDoc(
        "misc/search-engine-overview.pptx",
        "How Search Engines Work",
        (
            SlideSpec(
                "Search Engines",
                "A search engine finds the pages that match a query and ranks them by relevance.",
                "Graph search is a different topic; this deck is about text search.",
            ),
            SlideSpec(
                "Ranking with BM25",
                "BM25 scores a document by how often the query terms occur in it, how rare they "
                "are in the collection and how long the document is.",
                "BM25F extends BM25 with weights for fields such as titles.",
            ),
            SlideSpec(
                "Phrase Queries",
                'A phrase query such as "shortest path" matches only when the words appear next '
                "to each other and in the same order.",
                "Positions stored in the index make phrase matching possible.",
            ),
        ),
    ),
)


def unit_count(document: Document) -> int:
    return len(document.pages) if isinstance(document, PdfDoc) else len(document.slides)
