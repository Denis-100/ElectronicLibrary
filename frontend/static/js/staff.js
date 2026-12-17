const staffPanel = document.getElementById("staffPanel")
const staffMessage = document.getElementById("staffMessage")
const staffBooks = document.getElementById("staffBooks")
const bookForm = document.getElementById("bookForm")
const formTitle = document.getElementById("formTitle")

const titleInput = document.getElementById("title")
const authorInput = document.getElementById("author")
const genreInput = document.getElementById("genre")
const yearInput = document.getElementById("year")

let editingId = null

async function init() {
    const response = await fetch("/api/auth/me")

    if (!response.ok) {
        staffMessage.textContent = "Войдите в аккаунт через каталог"
        return
    }

    const user = await response.json()

    if (!["librarian", "admin"].includes(user.role)) {
        staffMessage.textContent = "Недостаточно прав"
        return
    }

    await loadGenres()

    staffPanel.hidden = false

    await loadStaffBooks()
}

async function loadStaffBooks() {
    const response = await fetch("/api/books")

    if (!response.ok) {
        staffMessage.textContent = "Ошибка загрузки книг"
        return
    }

    const books = await response.json()

    staffBooks.replaceChildren()

    if (books.length === 0) {
        staffBooks.textContent = "Книг пока нет"
    }

    for (const book of books) {
        renderStaffBook(book)
    }
}

function renderStaffBook(book) {
    const card = document.createElement("article")
    card.className = "book-card"

    const title = document.createElement("h3")
    title.className = "book-card__title"
    title.textContent = book.title

    const author = document.createElement("p")
    author.className = "book-card__author"
    author.textContent = book.author

    const button = document.createElement("button")
    button.className = "button button--primary"
    button.textContent = "Редактировать"

    button.addEventListener("click", () => {
        editingId = book.id

        titleInput.value = book.title
        authorInput.value = book.author
        genreInput.value = book.genre_id
        yearInput.value = book.publication_year ?? ""

        formTitle.textContent = "Редактирование книги"

        bookForm.scrollIntoView()
    })

    const archiveButton = document.createElement("button")
    archiveButton.className = "button button--danger"
    archiveButton.textContent = "Архивировать"

    archiveButton.addEventListener("click", async () => {
        const confirmed = confirm(`Архивировать книгу «${book.title}»?`)

        if (!confirmed) {
            return
        }

        try {
            const response = await fetch(`/api/books/${book.id}/archive`, {
                method: "POST",
            })

            const data = await response.json()

            if (!response.ok) {
                throw new Error(data.detail || "Ошибка архивирования")
            }

            if (editingId === book.id) {
                bookForm.reset()
            }

            staffMessage.textContent = "Книга архивирована"

            await loadStaffBooks()
        } catch (error) {
            staffMessage.textContent = error.message
        }
    })

    const actions = document.createElement("div")
    actions.className = "book-card__actions"

    actions.append(button, archiveButton)

    card.append(title, author, actions)
    staffBooks.append(card)
}

bookForm.addEventListener("submit", async (event) => {
    event.preventDefault()

    try {
        const isEditing = editingId !== null

        const url = isEditing ? `/api/books/${editingId}` : "/api/books"

        const response = await fetch(url, {
            method: isEditing ? "PUT" : "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({
                title: titleInput.value,
                author: authorInput.value,
                genre_id: Number(genreInput.value),
                publication_year: yearInput.value
                    ? Number(yearInput.value)
                    : null,
            }),
        })

        const data = await response.json()

        if (!response.ok) {
            throw new Error(
                typeof data.detail === "string"
                    ? data.detail
                    : "Некорректные данные",
            )
        }

        staffMessage.textContent = isEditing
            ? "Книга успешно изменена"
            : "Книга успешно добавлена"

        bookForm.reset()

        await loadStaffBooks()
    } catch (error) {
        staffMessage.textContent = error.message
    }
})

bookForm.addEventListener("reset", () => {
    editingId = null
    formTitle.textContent = "Добавление книги"
})

init()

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

            genreInput.append(option)
        }
    } catch (error) {
        staffMessage.textContent = error.message
    }
}