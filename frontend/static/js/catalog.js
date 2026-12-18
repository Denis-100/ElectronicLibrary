const booksContainer = document.getElementById("books")
const searchForm = document.getElementById("searchForm")
const searchInput = document.getElementById("search")
const message = document.getElementById("message")
const genreFilter = document.getElementById("genreFilter")
const yearFilter = document.getElementById("yearFilter")
const availabilityFilter = document.getElementById("availabilityFilter")
const sortBy = document.getElementById("sortBy")
const sortOrder = document.getElementById("sortOrder")
const resetFilters = document.getElementById("resetFilters")
let searchTimeout = null
let searchController = null
let catalogRole = null

function setCatalogRole(role) {
    catalogRole = role
    document.querySelectorAll("[data-reader-only]").forEach(element => {
        element.hidden = role !== "reader"
    })
}

async function loadGenres() {
    try {
        const response = await fetch("/api/books/genres")

        if (!response.ok) {
            throw new Error("Не удалось загрузить жанры")
        }

        const genres = await response.json()

        for (const genre of genres) {
            const option = document.createElement("option")

            option.value = genre.id
            option.textContent = genre.name

            genreFilter.append(option)
        }
    } catch (error) {
        genreFilter.options[0].textContent = error.message
    }
}

async function loadBooks() {
    clearTimeout(searchTimeout)
    searchController?.abort()

    if (!yearFilter.validity.valid) {
        message.textContent = "Укажите корректный год издания"
        booksContainer.replaceChildren()
        return
    }

    const controller = new AbortController()
    searchController = controller

    try {
        message.textContent = "Загрузка..."
        booksContainer.replaceChildren()

        const params = getSearchParams()

        const response = await fetch(`/api/books?${params}`, {
            signal: controller.signal,
        })

        if (!response.ok) {
            throw new Error("Не удалось загрузить книги")
        }

        const books = await response.json()

        if (controller.signal.aborted) {
            return
        }

        if (books.length === 0) {
            message.textContent = "Найдено книг: 0. Книги не найдены"
            return
        }

        message.textContent = `Найдено книг: ${books.length}`

        for (const book of books) {
            renderBook(book)
        }
    } catch (error) {
        if (controller.signal.aborted) {
            return
        }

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
    reserveButton.dataset.readerOnly = ""
    reserveButton.hidden = catalogRole !== "reader"

    reserveButton.addEventListener("click", () => {
        reserveBook(book.id, availability)
    })

    loadAvailability(book.id, availability)

    card.append(title, author, year, availability, reserveButton)
    booksContainer.append(card)
}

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

function getSearchParams() {
    const params = new URLSearchParams()

    params.set("query", searchInput.value)
    params.set("sort_by", sortBy.value)
    params.set("sort_order", sortOrder.value)

    if (genreFilter.value) {
        params.set("genre_id", genreFilter.value)
    }

    if (yearFilter.value) {
        params.set("publication_year", yearFilter.value)
    }

    if (availabilityFilter.value) {
        params.set("available", availabilityFilter.value)
    }

    return params
}

function scheduleSearch() {
    clearTimeout(searchTimeout)
    searchController?.abort()

    searchTimeout = setTimeout(loadBooks, 300)
}

searchInput.addEventListener("input", scheduleSearch)
yearFilter.addEventListener("input", scheduleSearch)

genreFilter.addEventListener("change", loadBooks)
availabilityFilter.addEventListener("change", loadBooks)
sortBy.addEventListener("change", loadBooks)
sortOrder.addEventListener("change", loadBooks)

searchForm.addEventListener("submit", (event) => {
    event.preventDefault()
    loadBooks()
})

resetFilters.addEventListener("click", () => {
    searchForm.reset()
    loadBooks()
})

loadGenres()
loadBooks()

const exportMessage = document.getElementById("exportMessage")

document.getElementById("exportAll").addEventListener("click", () => {
    downloadCsv("/api/books/export", exportMessage)
})

document.getElementById("exportFiltered").addEventListener("click", () => {
    if (!searchForm.reportValidity()) {
        return
    }

    const params = getSearchParams()

    downloadCsv(`/api/books/export?${params}`, exportMessage)
})
