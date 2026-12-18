const loginForm = document.getElementById("loginForm")
const registerForm = document.getElementById("registerForm")
const registerToggle = document.getElementById("registerToggle")
const registerCancel = document.getElementById("registerCancel")
const userAccount = document.getElementById("userAccount")
const userName = document.getElementById("userName")
const logoutButton = document.getElementById("logoutButton")
const authMessage = document.getElementById("authMessage")

async function loadUser() {
    try {
        const response = await fetch("/api/auth/me")
        const signedIn = response.ok

        loginForm.hidden = signedIn
        userAccount.hidden = !signedIn
        registerToggle.hidden = signedIn
        registerForm.hidden = true

        const user = signedIn ? await response.json() : null
        if (user) userName.textContent = user.full_name
        document.querySelectorAll("[data-staff-only]").forEach(element => {
            element.hidden = !["librarian", "admin"].includes(user?.role)
        })
        setCatalogRole(user?.role ?? null)
    } catch {
        authMessage.textContent = "Не удалось проверить авторизацию"
    }
}

function showError(data, fallback) {
    return typeof data.detail === "string" ? data.detail : fallback
}

registerToggle.addEventListener("click", () => {
    registerForm.hidden = !registerForm.hidden
    loginForm.hidden = !registerForm.hidden
    registerToggle.textContent = registerForm.hidden ? "Регистрация" : "Уже есть аккаунт"
    authMessage.textContent = ""
})

registerCancel.addEventListener("click", () => {
    registerForm.hidden = true
    loginForm.hidden = false
    registerToggle.textContent = "Регистрация"
    authMessage.textContent = ""
})

registerForm.addEventListener("submit", async (event) => {
    event.preventDefault()
    const form = new FormData(registerForm)

    try {
        const response = await fetch("/api/auth/register", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                full_name: form.get("full_name"),
                email: form.get("email"),
                password: form.get("password"),
            }),
        })
        const result = await response.json()
        if (!response.ok) {
            throw new Error(showError(result, "Регистрация отклонена"))
        }

        document.getElementById("email").value = result.email
        registerForm.reset()
        registerForm.hidden = true
        loginForm.hidden = false
        registerToggle.textContent = "Регистрация"
        authMessage.textContent = "Аккаунт создан. Теперь войдите."
    } catch (error) {
        authMessage.textContent = error.message
    }
})

loginForm.addEventListener("submit", async (event) => {
    event.preventDefault()
    authMessage.textContent = ""

    try {
        const response = await fetch("/api/auth/login", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                email: document.getElementById("email").value,
                password: document.getElementById("password").value,
            }),
        })
        const result = await response.json()
        if (!response.ok) {
            throw new Error(showError(result, "Ошибка входа"))
        }

        loginForm.reset()
        await loadUser()
    } catch (error) {
        authMessage.textContent = error.message
    }
})

logoutButton.addEventListener("click", async () => {
    try {
        const response = await fetch("/api/auth/logout", {method: "POST"})
        if (!response.ok) {
            throw new Error("Не удалось выйти из аккаунта")
        }

        authMessage.textContent = "Вы вышли из аккаунта"
        await loadUser()
    } catch (error) {
        authMessage.textContent = error.message
    }
})

loadUser()
