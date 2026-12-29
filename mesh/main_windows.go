package main

import (
	"bufio"
	"fmt"
	"os"
)

func platformNetwork(request) {}
func main() {
	s := bufio.NewScanner(os.Stdin)
	for s.Scan() {
		fmt.Println(string(handle(s.Bytes(), false)))
	}
	if current != nil {
		command(request{Op: "stop"}, false)
	}
}
