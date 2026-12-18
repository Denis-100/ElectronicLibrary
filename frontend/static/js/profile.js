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
