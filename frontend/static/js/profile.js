const profileContent = document.getElementById("profileContent")
const profileGuest = document.getElementById("profileGuest")
const profileMessage = document.getElementById("profileMessage")
const profileForm = document.getElementById("profileForm")
const passwordForm = document.getElementById("passwordForm")

function errorText(data, fallback) {
    return typeof data.detail === "string" ? data.detail : fallback
}

async function loadProfile() {
    try {
        const response = await fetch("/api/auth/me")
        if (!response.ok) {
            profileGuest.hidden = false
            profileContent.hidden = true
            return
        }

        const user = await response.json()
        profileForm.elements.namedItem("full_name").value = user.full_name
        profileForm.elements.namedItem("email").value = user.email
        document.getElementById("profileRole").textContent = ({
            reader: "Читатель",
            librarian: "Библиотекарь",
            admin: "Администратор",
        })[user.role] || user.role
        profileContent.hidden = false
        profileGuest.hidden = true
        await loadHistory(user.role)
    } catch {
        profileMessage.textContent = "Не удалось загрузить профиль"
    }
}

profileForm.addEventListener("submit", async (event) => {
    event.preventDefault()
    profileMessage.textContent = ""
    const form = new FormData(profileForm)

    try {
        const response = await fetch("/api/auth/me", {
            method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                full_name: form.get("full_name"),
                email: form.get("email"),
                current_password: form.get("current_password") || null,
            }),
        })
        const data = await response.json()
        if (!response.ok) {
            throw new Error(errorText(data, "Не удалось сохранить профиль"))
        }

        profileForm.elements.namedItem("current_password").value = ""
        profileMessage.textContent = "Профиль обновлён"
        await loadProfile()
    } catch (error) {
        profileMessage.textContent = error.message
    }
})

passwordForm.addEventListener("submit", async (event) => {
    event.preventDefault()
    profileMessage.textContent = ""

    const form = new FormData(passwordForm)
    const newPassword = form.get("new_password")
    if (newPassword !== form.get("confirm_password")) {
        profileMessage.textContent = "Новые пароли не совпадают"
        return
    }

    try {
        const response = await fetch("/api/auth/change-password", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                current_password: form.get("current_password"),
                new_password: newPassword,
            }),
        })
        const data = await response.json()
        if (!response.ok) {
            throw new Error(errorText(data, "Не удалось изменить пароль"))
        }

        passwordForm.reset()
        profileForm.reset()
        profileContent.hidden = true
        profileGuest.hidden = false
        profileMessage.textContent = data.message
    } catch (error) {
        profileMessage.textContent = error.message
    }
})

const historySection = document.getElementById("personalHistory")
const historyMessage = document.getElementById("historyMessage")
const reservationList = document.getElementById("myReservations")
const loanList = document.getElementById("myLoans")

function historyCard(record, details) {
    const card = document.createElement("article")
    const title = document.createElement("h3")
    title.textContent = record.title
    const author = document.createElement("p")
    author.textContent = record.author
    const text = document.createElement("p")
    text.textContent = details
    card.append(title, author, text)
    return card
}

function formatTime(value) {
    return new Date(value).toLocaleString("ru-RU", {timeZone: "Europe/Moscow"})
}

async function loadHistory(role) {
    historySection.hidden = false
    historyMessage.textContent = ""
    reservationList.replaceChildren()
    loanList.replaceChildren()
    try {
        const responses = await Promise.all([
            fetch("/api/me/reservations"), fetch("/api/me/loans")
        ])
        if (responses.some(response => !response.ok)) {
            throw new Error("Не удалось загрузить личную историю. Проверьте авторизацию.")
        }
        const [reservations, loans] = await Promise.all(responses.map(r => r.json()))
        const labels = {active: "Активен", cancelled: "Отменён", expired: "Истёк", completed: "Выдано"}
        for (const record of reservations) {
            const card = historyCard(record, `${labels[record.status]} · Срок: ${formatTime(record.expires_at)}`)
            if (role === "reader" && record.status === "active") {
                const button = document.createElement("button")
                button.className = "button"
                button.textContent = "Отменить резерв"
                button.addEventListener("click", async () => {
                    if (!window.confirm("Отменить резерв книги?")) return
                    button.disabled = true
                    try {
                        const response = await fetch(`/api/me/reservations/${record.id}/cancel`, {method: "POST"})
                        const data = await response.json()
                        if (!response.ok) throw new Error(errorText(data, "Не удалось отменить резерв"))
                        await loadHistory(role)
                    } catch (error) {
                        historyMessage.textContent = error.message
                        button.disabled = false
                    }
                })
                card.append(button)
            }
            reservationList.append(card)
        }
        if (!reservations.length) reservationList.textContent = "Резервов пока нет"
        for (const record of loans) {
            const status = record.returned_at ? `Возвращена: ${formatTime(record.returned_at)}` : "На руках"
            loanList.append(historyCard(record, `${status} · Срок: ${record.due_date} · Просрочка: ${record.overdue_days} дн.`))
        }
        if (!loans.length) loanList.textContent = "Выдач пока нет"
    } catch (error) {
        historyMessage.textContent = error.message
    }
}

document.getElementById("profileLogout").addEventListener("click", async () => {
    try {
        const response = await fetch("/api/auth/logout", {method: "POST"})
        if (!response.ok) throw new Error("Не удалось выйти из аккаунта")
        window.location.assign("/")
    } catch (error) {
        profileMessage.textContent = error.message
    }
})

loadProfile()
