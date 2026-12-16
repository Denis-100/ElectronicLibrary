const loginForm = document.getElementById("loginForm")
const userAccount = document.getElementById("userAccount")
const userName = document.getElementById("userName")
const logoutButton = document.getElementById("logoutButton")

async function loadUser() {
    const response = await fetch("/api/auth/me")

    loginForm.hidden = response.ok
    userAccount.hidden = !response.ok

    if (response.ok) {
        const user = await response.json()
        userName.textContent = user.full_name
    }
}

loginForm.addEventListener("submit", async (event) => {
    event.preventDefault()

    const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
        },
        body: JSON.stringify({
            email: document.getElementById("email").value,
            password: document.getElementById("password").value,
        }),
    })

    const data = await response.json()

    if (!response.ok) {
        alert(data.detail)
        return
    }

    loginForm.reset()
    await loadUser()
})

logoutButton.addEventListener("click", async () => {
    await fetch("/api/auth/logout", {
        method: "POST",
    })

    await loadUser()
})

loadUser()
