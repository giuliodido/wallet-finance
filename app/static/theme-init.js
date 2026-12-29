/* Eseguito in modo sincrono nell'<head>: applica il tema prima del primo paint (nessun flash). */
(function(){var t="dark";try{var s=localStorage.getItem("wallet-theme");if(s==="light"||s==="dark")t=s;}catch(e){}
document.documentElement.setAttribute("data-theme",t);})();
