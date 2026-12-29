const reveal = document.getElementById("reveal");
const password = document.querySelector('input[name="password"]');
reveal.addEventListener("change", () => {
  password.type = reveal.checked ? "text" : "password";
});
