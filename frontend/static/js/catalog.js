const booksContainer = document.getElementById("books")
const searchForm = document.getElementById("searchForm")
const searchInput = document.getElementById("search")
const message = document.getElementById("message")

async function loadBooks() {
    try {
        message.textContent = "Загрузка..."
        booksContainer.replaceChildren()

        const query = encodeURIComponent(searchInput.value)

        const response = await fetch(`/api/books?query=${query}`)

        if (!response.ok) {
            throw new Error("Не удалось загрузить книги")
        }

        const books = await response.json()

        if (books.length === 0) {
            message.textContent = "Книги не найдены"
            return
        }

        message.textContent = `Найдено книг: ${books.length}`

        for (const book of books) {
            renderBook(book)
        }
    } catch (error) {
        message.textContent = error.message
    }
}

function renderBook(book) {
    const card = document.createElement("article")
    card.className = "book-card"

    const title = document.createElement("h2")
    title.className = "book-card__title"
    title.textContent = book.title

    const author = document.createElement("p")
    author.className = "book-card__author"
    author.textContent = book.author

    const year = document.createElement("p")
    year.className = "book-card__year"
    year.textContent = book.publication_year ?? "Год не указан"

    const availability = document.createElement("p")
    availability.className = "book-card__availability"

    const reserveButton = document.createElement("button")
    reserveButton.className = "button button--primary"
    reserveButton.textContent = "Зарезервировать"

    reserveButton.addEventListener("click", () => {
        reserveBook(book.id, availability)
    })

    loadAvailability(book.id, availability)

    card.append(title, author, year, availability, reserveButton)
    booksContainer.append(card)
}

searchForm.addEventListener("submit", (event) => {
    event.preventDefault()
    loadBooks()
})

loadBooks()

async function loadAvailability(bookId, element) {
    try {
        const response = await fetch(`/api/books/${bookId}/availability`)

        if (!response.ok) {
            throw new Error("Ошибка загрузки")
        }

        const data = await response.json()

        element.textContent = `Свободных экземпляров: ${data.available_count}`
    } catch (error) {
        element.textContent = "Доступность неизвестна"
    }
}

async function reserveBook(bookId, availability) {
    try {
        const response = await fetch(`/api/books/${bookId}/reserve`, {
            method: "POST",
        })

        const data = await response.json()

        if (!response.ok) {
            throw new Error(data.detail)
        }

        message.textContent = "Книга успешно зарезервирована"

        await loadAvailability(bookId, availability)
    } catch (error) {
        message.textContent = error.message
    }
}